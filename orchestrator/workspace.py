"""Workspace management for Harness V2.

Manages the per-run output directory and provides the file-based
communication layer between agents.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("harness")


class Workspace:
    """Manages the workspace directory for a single harness run.

    Provides methods to read/write artifacts, specs, sprint plans,
    evaluation reports, and feedback files.
    """

    def __init__(self, base_dir: str | Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.run_dir: Path | None = None

    def create(self, run_id: str) -> Path:
        """Create a new workspace for a run.

        Args:
            run_id: Unique identifier for this run.

        Returns:
            Path to the created run directory.
        """
        self.run_dir = self.base_dir / run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"Workspace created: {self.run_dir}")
        return self.run_dir

    def load(self, run_id: str) -> Path:
        """Load an existing workspace for resumption.

        Args:
            run_id: The run ID to load.

        Returns:
            Path to the run directory.

        Raises:
            FileNotFoundError: If the workspace doesn't exist.
        """
        run_dir = self.base_dir / run_id
        if not run_dir.exists():
            raise FileNotFoundError(f"Workspace not found: {run_dir}")
        self.run_dir = run_dir
        return run_dir

    def _ensure_run_dir(self) -> Path:
        """Ensure run_dir is set."""
        if self.run_dir is None:
            raise RuntimeError("Workspace not initialized. Call create() or load() first.")
        return self.run_dir

    def _round_dir(self, round_num: int) -> Path:
        """Get the directory for a specific round."""
        run_dir = self._ensure_run_dir()
        round_dir = run_dir / f"round_{round_num:03d}"
        round_dir.mkdir(parents=True, exist_ok=True)
        return round_dir

    # ── Spec and Sprint Plan ──────────────────────────────────────────

    def write_spec(self, spec_text: str) -> None:
        """Write the project specification."""
        run_dir = self._ensure_run_dir()
        (run_dir / "spec.md").write_text(spec_text, encoding="utf-8")

    def get_spec(self) -> str:
        """Read the project specification."""
        run_dir = self._ensure_run_dir()
        path = run_dir / "spec.md"
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_sprint_plan(self, sprints: list[dict[str, Any]], tech_stack: list[str]) -> None:
        """Write the sprint plan as JSON."""
        run_dir = self._ensure_run_dir()
        data = {"sprints": sprints, "tech_stack": tech_stack}
        (run_dir / "sprint_plan.json").write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def get_sprint_plan(self) -> dict[str, Any]:
        """Read the sprint plan."""
        run_dir = self._ensure_run_dir()
        path = run_dir / "sprint_plan.json"
        if not path.exists():
            return {"sprints": [], "tech_stack": []}
        return json.loads(path.read_text(encoding="utf-8"))

    # ── Round Artifacts ───────────────────────────────────────────────

    def write_artifact(self, round_num: int, filename: str, content: str) -> None:
        """Write an artifact file for a specific round."""
        round_dir = self._round_dir(round_num)
        path = round_dir / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def read_artifact(self, round_num: int, filename: str) -> str:
        """Read an artifact file from a specific round."""
        round_dir = self._round_dir(round_num)
        path = round_dir / filename
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_generator_log(self, round_num: int, content: str) -> None:
        """Write the generator's self-assessment log."""
        self.write_artifact(round_num, "generator_log.md", content)

    def write_generator_changes(self, round_num: int, changes: dict[str, Any]) -> None:
        """Write the generator's file change manifest."""
        self.write_artifact(round_num, "generator_changes.json", json.dumps(changes, indent=2))

    def write_evaluation_report(self, round_num: int, report: dict[str, Any]) -> None:
        """Write the evaluator's structured report."""
        self.write_artifact(round_num, "evaluation_report.json", json.dumps(report, indent=2, ensure_ascii=False))

    def write_feedback(self, round_num: int, feedback_text: str) -> None:
        """Write the evaluator's human-readable feedback."""
        self.write_artifact(round_num, "feedback.md", feedback_text)

    def get_latest_feedback(self) -> str:
        """Read the most recent evaluator feedback."""
        run_dir = self._ensure_run_dir()
        rounds = self.list_rounds()
        for round_num in reversed(rounds):
            feedback = self.read_artifact(round_num, "feedback.md")
            if feedback:
                return feedback
        return ""

    def get_generator_log(self, round_num: int) -> str:
        """Read the generator's log for a specific round."""
        return self.read_artifact(round_num, "generator_log.md")

    # ── Source Code ────────────────────────────────────────────────────

    def write_source_file(self, filename: str, content: str) -> Path:
        """Write a source file to the workspace src/ directory."""
        run_dir = self._ensure_run_dir()
        path = run_dir / "src" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def read_source_file(self, filename: str) -> str:
        """Read a source file from the workspace src/ directory."""
        run_dir = self._ensure_run_dir()
        path = run_dir / "src" / filename
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def get_source_tree(self) -> str:
        """Get a directory listing of the source code."""
        run_dir = self._ensure_run_dir()
        src_dir = run_dir / "src"
        if not src_dir.exists():
            return "(no source files yet)"

        lines = []
        for item in sorted(src_dir.rglob("*")):
            if item.is_file():
                rel = item.relative_to(run_dir)
                size = item.stat().st_size
                lines.append(f"  {rel} ({size} bytes)")
            else:
                rel = item.relative_to(run_dir)
                lines.append(f"  {rel}/")

        return "\n".join(lines) if lines else "(empty src directory)"

    def get_all_source_files(self) -> dict[str, str]:
        """Read all source files in the workspace.

        Returns:
            Dict of relative_path -> file_content.
        """
        run_dir = self._ensure_run_dir()
        src_dir = run_dir / "src"
        if not src_dir.exists():
            # Also check the root for files that might not be in src/
            files = {}
            for ext in ("*.py", "*.js", "*.ts", "*.html", "*.css", "*.json", "*.yaml", "*.toml"):
                for f in run_dir.glob(ext):
                    if f.name not in ("state.json", "sprint_plan.json"):
                        rel = str(f.relative_to(run_dir))
                        files[rel] = f.read_text(encoding="utf-8")
            return files

        _TEXT_EXTENSIONS = {
            ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css",
            ".json", ".yaml", ".yml", ".toml", ".md", ".txt", ".cfg",
            ".ini", ".sh", ".bash", ".env", ".sql", ".xml", ".csv",
        }
        files = {}
        for f in sorted(src_dir.rglob("*")):
            if f.is_file() and f.suffix in _TEXT_EXTENSIONS and "__pycache__" not in f.parts:
                rel = str(f.relative_to(run_dir))
                try:
                    files[rel] = f.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    files[rel] = f.read_text(encoding="utf-8", errors="replace")
        return files

    # ── State Management ──────────────────────────────────────────────

    def write_state(self, state: dict[str, Any]) -> None:
        """Write the current harness state."""
        run_dir = self._ensure_run_dir()
        state["updated_at"] = time.time()
        (run_dir / "state.json").write_text(
            json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def get_state(self) -> dict[str, Any]:
        """Read the current harness state."""
        run_dir = self._ensure_run_dir()
        path = run_dir / "state.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    # ── Utility ───────────────────────────────────────────────────────

    def list_rounds(self) -> list[int]:
        """List all round numbers that have artifacts."""
        run_dir = self._ensure_run_dir()
        rounds = []
        for d in sorted(run_dir.iterdir()):
            if d.is_dir() and d.name.startswith("round_"):
                try:
                    rounds.append(int(d.name.split("_")[1]))
                except (IndexError, ValueError):
                    pass
        return rounds

    def write_summary(self, summary: dict[str, Any]) -> None:
        """Write the final run summary."""
        run_dir = self._ensure_run_dir()
        (run_dir / "summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    @property
    def src_dir(self) -> Path:
        """Get the source directory path."""
        return self._ensure_run_dir() / "src"

    @property
    def root_dir(self) -> Path:
        """Get the run root directory path."""
        return self._ensure_run_dir()
