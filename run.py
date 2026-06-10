#!/usr/bin/env python3
"""Harness V2 — CLI entry point.

Three-agent autonomous development harness inspired by Anthropic's
harness design for long-running applications.

Usage:
    python run.py --prompt "Build a CLI task manager"
    python run.py --prompt-file prompt.txt --output-dir ./my_app
    python run.py --resume <run_id>
    python run.py --status <run_id>
    python run.py --list
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent))


def cmd_run(args: argparse.Namespace) -> int:
    """Execute a new harness run."""
    from core.config import HarnessConfig
    from core.logger import setup_logger, console
    from orchestrator.runner import HarnessRunner

    # Load prompt
    prompt = args.prompt
    if args.prompt_file:
        prompt_path = Path(args.prompt_file)
        if not prompt_path.exists():
            console.print(f"[red]Error: prompt file not found: {prompt_path}[/red]")
            return 1
        prompt = prompt_path.read_text(encoding="utf-8").strip()

    if not prompt:
        console.print("[red]Error: no prompt provided. Use --prompt or --prompt-file.[/red]")
        return 1

    # Load config
    config_path = Path(args.config)
    if not config_path.exists():
        console.print(f"[red]Error: config file not found: {config_path}[/red]")
        return 1

    try:
        config = HarnessConfig.from_yaml(config_path)
    except Exception as e:
        console.print(f"[red]Error loading config: {e}[/red]")
        return 1

    # Override output dir if specified
    if args.output_dir:
        config.workspace.base_dir = args.output_dir

    # Override max rounds if specified
    if args.max_rounds:
        config.orchestration.max_rounds = args.max_rounds

    # Override pass threshold if specified
    if args.pass_threshold:
        config.orchestration.pass_threshold = args.pass_threshold

    # Setup logger
    if args.verbose:
        config.logging.level = "DEBUG"
    logger = setup_logger("harness", config.logging)

    # Run the harness
    runner = HarnessRunner(config)
    result = runner.run(
        user_prompt=prompt,
        dry_run=args.dry_run,
        skip_eval=args.skip_eval,
    )

    return 0 if result.success else 1


def cmd_resume(args: argparse.Namespace) -> int:
    """Resume a previous run."""
    from core.config import HarnessConfig
    from core.logger import setup_logger, console
    from orchestrator.runner import HarnessRunner

    config_path = Path(args.config)
    if not config_path.exists():
        console.print(f"[red]Error: config file not found: {config_path}[/red]")
        return 1

    try:
        config = HarnessConfig.from_yaml(config_path)
    except Exception as e:
        console.print(f"[red]Error loading config: {e}[/red]")
        return 1

    if args.verbose:
        config.logging.level = "DEBUG"
    logger = setup_logger("harness", config.logging)

    runner = HarnessRunner(config)
    result = runner.resume(args.resume)

    return 0 if result.success else 1


def cmd_status(args: argparse.Namespace) -> int:
    """Show the status of a previous run."""
    from core.logger import console

    # Find the run directory
    base_dir = Path(args.output_dir or "./output")
    run_dir = base_dir / args.status

    if not run_dir.exists():
        console.print(f"[red]Run not found: {args.status}[/red]")
        return 1

    # Read state
    state_path = run_dir / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        console.print(f"\n[bold]Run: {args.status}[/bold]")
        console.print(f"  State:   {state.get('state', 'unknown')}")
        console.print(f"  Sprint:  {state.get('sprint_index', 0) + 1}")
        console.print(f"  Round:   {state.get('round_num', 0)}")
        console.print(f"  Scores:  {state.get('scores', [])}")
        elapsed = time.time() - state.get("started_at", time.time())
        console.print(f"  Elapsed: {elapsed:.0f}s")
    else:
        console.print(f"[yellow]No state file found for run {args.status}[/yellow]")

    # Read summary if exists
    summary_path = run_dir / "summary.json"
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        console.print(f"\n[bold]Summary:[/bold]")
        console.print(f"  Success:  {summary.get('success', False)}")
        console.print(f"  Duration: {summary.get('duration_seconds', 0):.0f}s")
        console.print(f"  Sprints:  {summary.get('sprints_passed', 0)}/{summary.get('sprints_total', 0)} passed")
        if "tokens" in summary:
            t = summary["tokens"]
            console.print(f"  Tokens:   {t.get('total', 0):,}")
            console.print(f"  Cost:     ${t.get('cost_usd', 0):.2f}")

    return 0


def cmd_list(args: argparse.Namespace) -> int:
    """List all previous runs."""
    from core.logger import console

    base_dir = Path(args.output_dir or "./output")
    if not base_dir.exists():
        console.print("[yellow]No runs found (output directory doesn't exist)[/yellow]")
        return 0

    runs = sorted([d for d in base_dir.iterdir() if d.is_dir()])
    if not runs:
        console.print("[yellow]No runs found[/yellow]")
        return 0

    console.print(f"\n[bold]Runs in {base_dir}:[/bold]\n")
    for run_dir in runs:
        state_path = run_dir / "state.json"
        state = "unknown"
        if state_path.exists():
            try:
                data = json.loads(state_path.read_text(encoding="utf-8"))
                state = data.get("state", "unknown")
            except Exception:
                pass

        summary_path = run_dir / "summary.json"
        cost = ""
        if summary_path.exists():
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
                tokens = summary.get("tokens", {})
                cost = f" | ${tokens.get('cost_usd', 0):.2f}"
            except Exception:
                pass

        console.print(f"  {run_dir.name}  [{state}]{cost}")

    console.print()
    return 0


def main() -> int:
    """Parse arguments and dispatch to the appropriate command."""
    parser = argparse.ArgumentParser(
        prog="harness",
        description="Harness V2 — Three-agent autonomous development system",
    )
    parser.add_argument(
        "--config", default="config.yaml",
        help="Path to config file (default: config.yaml)",
    )
    parser.add_argument(
        "--output-dir", default=None,
        help="Base directory for run outputs (overrides config)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true",
        help="Enable debug logging",
    )

    subparsers = parser.add_subparsers(dest="command")

    # Run command
    run_parser = subparsers.add_parser("run", help="Start a new harness run")
    run_group = run_parser.add_mutually_exclusive_group()
    run_group.add_argument("--prompt", default=None, help="Project description prompt")
    run_group.add_argument("--prompt-file", default=None, help="Path to prompt file")
    run_parser.add_argument("--max-rounds", type=int, default=None, help="Max generator-evaluator iterations")
    run_parser.add_argument("--pass-threshold", type=float, default=None, help="Min evaluator score to pass (0.0-1.0)")
    run_parser.add_argument("--dry-run", action="store_true", help="Run planner only")
    run_parser.add_argument("--skip-eval", action="store_true", help="Skip evaluator")

    # Resume command
    resume_parser = subparsers.add_parser("resume", help="Resume a previous run")
    resume_parser.add_argument("resume", help="Run ID to resume")

    # Status command
    status_parser = subparsers.add_parser("status", help="Show status of a run")
    status_parser.add_argument("status", help="Run ID to check")

    # List command
    subparsers.add_parser("list", help="List all runs")

    args = parser.parse_args()

    # Handle legacy flat args (without subcommand)
    if args.command is None:
        # Check if --prompt was passed at top level
        if hasattr(args, "prompt") and args.prompt:
            args.command = "run"
            args.dry_run = getattr(args, "dry_run", False)
            args.skip_eval = getattr(args, "skip_eval", False)
            args.max_rounds = getattr(args, "max_rounds", None)
            args.pass_threshold = getattr(args, "pass_threshold", None)
            args.prompt_file = getattr(args, "prompt_file", None)
        else:
            parser.print_help()
            return 0

    # Dispatch
    if args.command == "run":
        return cmd_run(args)
    elif args.command == "resume":
        return cmd_resume(args)
    elif args.command == "status":
        return cmd_status(args)
    elif args.command == "list":
        return cmd_list(args)
    else:
        parser.print_help()
        return 0


if __name__ == "__main__":
    sys.exit(main())
