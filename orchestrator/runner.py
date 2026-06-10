"""Harness runner for Harness V2.

Top-level orchestration: coordinates the Planner, Generator, and Evaluator
agents through the full build pipeline.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import HarnessConfig
from core.llm_client import LLMClient, TokenSummary
from core.logger import log_phase, log_agent, log_progress, set_log_context
from core.tools import ToolRegistry
from agents.planner import PlannerAgent, PlanResult, Sprint
from agents.generator import GeneratorAgent, GenerationResult
from agents.evaluator import EvaluatorAgent, EvaluationResult
from orchestrator.state_machine import StateMachine, HarnessState
from orchestrator.workspace import Workspace
from orchestrator.context import ContextBuilder

logger = logging.getLogger("harness")


@dataclass
class SprintResult:
    """Result for a single sprint after all rounds."""

    sprint: Sprint
    rounds_used: int = 0
    final_score: float = 0.0
    passed: bool = False
    generation_result: GenerationResult | None = None
    evaluation_result: EvaluationResult | None = None


@dataclass
class RunResult:
    """Result from the full harness run."""

    run_id: str = ""
    plan_result: PlanResult | None = None
    sprint_results: list[SprintResult] = field(default_factory=list)
    token_summary: TokenSummary | None = None
    total_duration_seconds: float = 0.0
    success: bool = False
    error: str = ""


class HarnessRunner:
    """Top-level harness coordinator.

    Orchestrates: Plan once → for each sprint: Generate → Evaluate → repeat.
    """

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self.workspace: Workspace | None = None
        self.state_machine: StateMachine | None = None
        self.llm_client: LLMClient | None = None
        self.tools: ToolRegistry | None = None
        self.planner: PlannerAgent | None = None
        self.generator: GeneratorAgent | None = None
        self.evaluator: EvaluatorAgent | None = None
        self.context_builder: ContextBuilder | None = None

    def _init_components(self, run_id: str) -> None:
        """Initialize all harness components for a run."""
        # Workspace
        self.workspace = Workspace(Path(self.config.workspace.base_dir))
        self.workspace.create(run_id)

        # State machine
        self.state_machine = StateMachine()

        # LLM client
        self.llm_client = LLMClient(self.config)

        # Tools (workspace dir is the tool sandbox)
        self.tools = ToolRegistry(self.config.tools, self.workspace.root_dir)

        # Agents
        self.planner = PlannerAgent("planner", self.config, self.llm_client, self.tools)
        self.generator = GeneratorAgent("generator", self.config, self.llm_client, self.tools)
        self.evaluator = EvaluatorAgent(
            "evaluator",
            self.config,
            self.llm_client,
            self.tools,
            pass_threshold=self.config.orchestration.pass_threshold,
        )

        # Context builder
        self.context_builder = ContextBuilder(self.workspace)

    def run(self, user_prompt: str, dry_run: bool = False, skip_eval: bool = False) -> RunResult:
        """Execute the full harness pipeline.

        Args:
            user_prompt: The user's project description.
            dry_run: If True, only run the planner (no code generation).
            skip_eval: If True, skip the evaluator (single generation pass).

        Returns:
            RunResult with plan, sprint results, and token usage.
        """
        run_id = f"run_{uuid.uuid4().hex[:8]}_{int(time.time())}"
        start_time = time.time()
        result = RunResult(run_id=run_id)

        log_phase(logger, "init", f"Starting harness run {run_id}")
        log_progress(logger, f"Prompt: {user_prompt[:100]}...")

        try:
            self._init_components(run_id)

            # Save initial state
            self._save_state()

            # ── PLANNING ──────────────────────────────────────────
            log_phase(logger, "planning", "Generating project specification and sprint plan")
            self.state_machine.transition(HarnessState.PLANNING, "Starting planning phase")
            self._save_state()

            plan_result = self._run_planning_phase(user_prompt)
            result.plan_result = plan_result

            # Write spec and sprint plan to workspace
            self.workspace.write_spec(plan_result.spec_text)
            sprint_dicts = [
                {
                    "id": s.id,
                    "name": s.name,
                    "description": s.description,
                    "acceptance_criteria": s.acceptance_criteria,
                    "files_to_create": s.files_to_create,
                    "files_to_modify": s.files_to_modify,
                    "dependencies": s.dependencies,
                    "complexity": s.complexity,
                }
                for s in plan_result.sprints
            ]
            self.workspace.write_sprint_plan(sprint_dicts, plan_result.tech_stack)

            log_progress(logger, f"Plan: {len(plan_result.sprints)} sprints, tech: {plan_result.tech_stack}")

            if dry_run:
                log_phase(logger, "done", "Dry run complete (planning only)")
                result.success = True
                result.total_duration_seconds = time.time() - start_time
                return result

            # ── GENERATE + EVALUATE (per sprint) ─────────────────
            for i, sprint in enumerate(plan_result.sprints):
                self.state_machine.sprint_index = i
                self.state_machine.reset_round()
                log_phase(
                    logger, "generating",
                    f"Sprint {i + 1}/{len(plan_result.sprints)}: {sprint.name}"
                )

                sprint_result = self._run_sprint(sprint, skip_eval)
                result.sprint_results.append(sprint_result)

                if not sprint_result.passed and not skip_eval:
                    log_progress(
                        logger,
                        f"Sprint {sprint.name} did not pass (score: {sprint_result.final_score:.2f}). "
                        f"Continuing to next sprint."
                    )

            # ── DONE ──────────────────────────────────────────────
            self.state_machine.transition(HarnessState.DONE, "All sprints processed")
            self._save_state()

            result.success = True
            result.total_duration_seconds = time.time() - start_time
            result.token_summary = self.llm_client.token_tracker.summary(self.config)

            # Write final summary
            self._write_run_summary(result)
            self._print_final_summary(result)

        except Exception as e:
            logger.error(f"Run failed: {e}", exc_info=True)
            result.success = False
            result.error = str(e)
            result.total_duration_seconds = time.time() - start_time

            if self.state_machine:
                try:
                    self.state_machine.transition(HarnessState.ERROR, str(e))
                    self._save_state()
                except Exception:
                    pass

        return result

    def resume(self, run_id: str) -> RunResult:
        """Resume a crashed or interrupted run.

        Args:
            run_id: The run ID to resume.

        Returns:
            RunResult from the resumed run.
        """
        start_time = time.time()
        result = RunResult(run_id=run_id)

        log_phase(logger, "init", f"Resuming run {run_id}")

        try:
            # Load workspace
            self.workspace = Workspace(Path(self.config.workspace.base_dir))
            self.workspace.load(run_id)

            # Load state machine
            state_path = self.workspace.root_dir / "state.json"
            self.state_machine = StateMachine.load(state_path)

            # Init other components
            self.llm_client = LLMClient(self.config)
            self.tools = ToolRegistry(self.config.tools, self.workspace.root_dir)
            self.planner = PlannerAgent("planner", self.config, self.llm_client, self.tools)
            self.generator = GeneratorAgent("generator", self.config, self.llm_client, self.tools)
            self.evaluator = EvaluatorAgent(
                "evaluator",
                self.config,
                self.llm_client,
                self.tools,
                pass_threshold=self.config.orchestration.pass_threshold,
            )
            self.context_builder = ContextBuilder(self.workspace)

            # Load sprint plan
            sprint_plan_data = self.workspace.get_sprint_plan()
            sprints = []
            for s in sprint_plan_data.get("sprints", []):
                sprints.append(Sprint(
                    id=s["id"],
                    name=s["name"],
                    description=s.get("description", ""),
                    acceptance_criteria=s.get("acceptance_criteria", []),
                    files_to_create=s.get("files_to_create", []),
                    files_to_modify=s.get("files_to_modify", []),
                    dependencies=s.get("dependencies", []),
                    complexity=s.get("complexity", "medium"),
                ))

            # Determine where to resume from
            current_sprint = self.state_machine.sprint_index
            current_round = self.state_machine.round_num
            current_state = self.state_machine.state

            log_progress(
                logger,
                f"Resuming from: sprint {current_sprint + 1}, "
                f"round {current_round}, state {current_state.value}"
            )

            # Resume sprint processing
            for i in range(current_sprint, len(sprints)):
                sprint = sprints[i]
                self.state_machine.sprint_index = i

                if i == current_sprint and current_round > 0:
                    self.state_machine.round_num = current_round
                else:
                    self.state_machine.reset_round()

                log_phase(
                    logger, "generating",
                    f"Sprint {i + 1}/{len(sprints)}: {sprint.name}"
                )

                sprint_result = self._run_sprint(sprint, skip_eval=False)
                result.sprint_results.append(sprint_result)

            # Done
            self.state_machine.transition(HarnessState.DONE, "All sprints processed")
            self._save_state()

            result.success = True
            result.total_duration_seconds = time.time() - start_time
            result.token_summary = self.llm_client.token_tracker.summary(self.config)
            self._write_run_summary(result)
            self._print_final_summary(result)

        except Exception as e:
            logger.error(f"Resume failed: {e}", exc_info=True)
            result.success = False
            result.error = str(e)
            result.total_duration_seconds = time.time() - start_time

        return result

    # ── Phase Runners ─────────────────────────────────────────────────

    def _run_planning_phase(self, user_prompt: str) -> PlanResult:
        """Run the planner agent."""
        log_agent(logger, "planner", "Generating spec and sprint plan")
        plan_result = self.planner.plan(user_prompt)
        self._save_state()
        return plan_result

    def _run_sprint(self, sprint: Sprint, skip_eval: bool = False) -> SprintResult:
        """Run all rounds for a single sprint.

        Args:
            sprint: The sprint to process.
            skip_eval: If True, skip evaluation.

        Returns:
            SprintResult with the final outcome.
        """
        sprint_result = SprintResult(sprint=sprint)
        max_rounds = self.config.orchestration.max_rounds
        feedback: str | None = None

        for round_num in range(1, max_rounds + 1):
            self.state_machine.round_num = round_num

            # Check budget
            if not self.llm_client.check_budget():
                log_progress(logger, "Budget limit reached, stopping iterations")
                break

            # ── GENERATE ──────────────────────────────────────
            if self.state_machine.state != HarnessState.GENERATING:
                self.state_machine.transition(HarnessState.GENERATING, f"Round {round_num}")
            self._save_state()

            log_agent(logger, "generator", f"Round {round_num}: implementing {sprint.name}", round_num)

            gen_result = self.generator.generate(
                sprint=sprint,
                round_num=round_num,
                spec_text=self.workspace.get_spec(),
                feedback=feedback,
            )
            sprint_result.generation_result = gen_result

            # Save generator artifacts
            self.workspace.write_generator_log(round_num, gen_result.self_assessment)
            self.workspace.write_generator_changes(round_num, {
                "files_created": gen_result.files_created,
                "files_modified": gen_result.files_modified,
            })

            if skip_eval:
                sprint_result.passed = True
                sprint_result.rounds_used = round_num
                break

            # ── EVALUATE ──────────────────────────────────────
            self.state_machine.transition(HarnessState.EVALUATING, f"Round {round_num}")
            self._save_state()

            log_agent(logger, "evaluator", f"Round {round_num}: reviewing {sprint.name}", round_num)

            source_files = self.workspace.get_all_source_files()
            eval_result = self.evaluator.evaluate(
                sprint=sprint,
                round_num=round_num,
                spec_text=self.workspace.get_spec(),
                generator_log=gen_result.self_assessment,
                source_files=source_files,
            )
            sprint_result.evaluation_result = eval_result
            sprint_result.final_score = eval_result.score

            # Save evaluation artifacts
            report = {
                "score": eval_result.score,
                "passed": eval_result.passed,
                "criterion_results": [
                    {
                        "criterion": cr.criterion,
                        "status": cr.status,
                        "finding": cr.finding,
                        "severity": cr.severity,
                        "suggested_fix": cr.suggested_fix,
                    }
                    for cr in eval_result.criterion_results
                ],
                "summary": eval_result.summary,
                "actionable_feedback": eval_result.actionable_feedback,
            }
            self.workspace.write_evaluation_report(round_num, report)
            self.workspace.write_feedback(round_num, eval_result.feedback_text)

            self.state_machine.add_score(eval_result.score)
            sprint_result.rounds_used = round_num

            log_progress(
                logger,
                f"Round {round_num}: score={eval_result.score:.2f}, "
                f"passed={eval_result.passed}"
            )

            # Check if passed
            if eval_result.passed:
                sprint_result.passed = True
                self.state_machine.transition(HarnessState.COMPLETED, f"Passed at round {round_num}")
                self._save_state()
                break

            # Check convergence
            if self.state_machine.is_converging(
                self.config.orchestration.convergence_window,
                self.config.orchestration.convergence_min_improvement,
            ):
                log_progress(logger, "Scores converging, stopping iterations")
                self.state_machine.transition(HarnessState.COMPLETED, "Convergence detected")
                self._save_state()
                break

            # Prepare feedback for next round
            feedback = eval_result.feedback_text

        return sprint_result

    # ── Helpers ───────────────────────────────────────────────────────

    def _save_state(self) -> None:
        """Persist current state to workspace."""
        if self.workspace and self.state_machine:
            state_path = self.workspace.root_dir / "state.json"
            self.state_machine.save(state_path)
            self.workspace.write_state(self.state_machine.to_dict())

    def _write_run_summary(self, result: RunResult) -> None:
        """Write a final summary to the workspace."""
        if not self.workspace:
            return

        summary = {
            "run_id": result.run_id,
            "success": result.success,
            "duration_seconds": round(result.total_duration_seconds, 1),
            "sprints_total": len(result.sprint_results),
            "sprints_passed": sum(1 for s in result.sprint_results if s.passed),
            "total_rounds": sum(s.rounds_used for s in result.sprint_results),
            "error": result.error,
        }

        if result.token_summary:
            summary["tokens"] = {
                "total": result.token_summary.total_tokens,
                "prompt": result.token_summary.total_prompt_tokens,
                "completion": result.token_summary.total_completion_tokens,
                "cost_usd": result.token_summary.estimated_cost_usd,
            }

        if result.plan_result:
            summary["tech_stack"] = result.plan_result.tech_stack

        self.workspace.write_summary(summary)

    def _print_final_summary(self, result: RunResult) -> None:
        """Print a human-readable summary to the console."""
        from core.logger import console

        console.print()
        console.print("[bold]═══ Run Summary ═══[/bold]")
        console.print(f"  Run ID:    {result.run_id}")
        console.print(f"  Duration:  {result.total_duration_seconds:.0f}s")
        console.print(f"  Success:   {'Yes' if result.success else 'No'}")

        if result.plan_result:
            console.print(f"  Sprints:   {len(result.plan_result.sprints)} planned")
            passed = sum(1 for s in result.sprint_results if s.passed)
            console.print(f"             {passed} passed")

        if result.token_summary:
            console.print(f"  Tokens:    {result.token_summary.total_tokens:,}")
            console.print(f"  Cost:      ${result.token_summary.estimated_cost_usd:.2f}")

        if result.error:
            console.print(f"  [red]Error: {result.error}[/red]")

        if self.workspace:
            console.print(f"  Output:    {self.workspace.root_dir}")
        console.print()
