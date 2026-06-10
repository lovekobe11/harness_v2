"""Context builder for Harness V2.

Assembles context messages injected into each agent's first prompt,
reading relevant files from the workspace.
"""

from __future__ import annotations

import logging
from typing import Any

from agents.planner import Sprint
from orchestrator.workspace import Workspace

logger = logging.getLogger("harness")


class ContextBuilder:
    """Builds context messages for each agent from workspace files.

    Each agent gets a fresh context assembled from relevant workspace
    artifacts, not from previous conversation history.
    """

    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace

    def build_planner_context(self, user_prompt: str) -> str:
        """Build context for the planner agent.

        Args:
            user_prompt: The user's original project description.

        Returns:
            Context string for the planner's first message.
        """
        return f"""You are planning a new project. Here is what the user wants:

{user_prompt}

Expand this into a comprehensive specification and sprint plan.
"""

    def build_generator_context(
        self,
        sprint: Sprint,
        round_num: int,
        feedback: str | None = None,
    ) -> str:
        """Build context for the generator agent.

        Args:
            sprint: The current sprint to implement.
            round_num: Current iteration round.
            feedback: Evaluator feedback from a previous round.

        Returns:
            Context string for the generator's first message.
        """
        spec = self.workspace.get_spec()
        source_tree = self.workspace.get_source_tree()

        parts = [f"## Project Specification\n\n{spec}\n"]

        parts.append(f"## Current Sprint: {sprint.name} (Sprint {sprint.id})\n")
        parts.append(f"**Description:** {sprint.description}\n")
        parts.append("**Acceptance Criteria:**")
        for c in sprint.acceptance_criteria:
            parts.append(f"- {c}")
        parts.append("")

        if sprint.files_to_create:
            parts.append("**Files to Create:**")
            for f in sprint.files_to_create:
                parts.append(f"- {f}")
            parts.append("")

        parts.append(f"## Current Source Tree\n```\n{source_tree}\n```\n")

        if feedback:
            parts.append(f"## Evaluator Feedback (Round {round_num - 1})\n")
            parts.append("**IMPORTANT:** Address each finding before new work.\n")
            parts.append(feedback)
            parts.append("")

        return "\n".join(parts)

    def build_evaluator_context(
        self,
        sprint: Sprint,
        round_num: int,
    ) -> str:
        """Build context for the evaluator agent.

        Args:
            sprint: The sprint being evaluated.
            round_num: Current iteration round.

        Returns:
            Context string for the evaluator's first message.
        """
        spec = self.workspace.get_spec()
        source_tree = self.workspace.get_source_tree()
        generator_log = self.workspace.get_generator_log(round_num)

        parts = [f"## Project Specification\n\n{spec}\n"]

        parts.append(f"## Sprint Under Evaluation: {sprint.name} (Sprint {sprint.id})\n")
        parts.append(f"**Description:** {sprint.description}\n")
        parts.append("**Acceptance Criteria:**")
        for c in sprint.acceptance_criteria:
            parts.append(f"- {c}")
        parts.append("")

        parts.append(f"## Source Tree\n```\n{source_tree}\n```\n")

        if generator_log:
            parts.append(f"## Generator's Self-Assessment\n\n{generator_log}\n")

        parts.append(
            "Use `read_file` and `list_files` tools to inspect the generated code.\n"
            "Use `run_python` to execute any test files.\n"
            "Be strict and skeptical — verify everything."
        )

        return "\n".join(parts)
