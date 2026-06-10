"""Planner agent for Harness V2.

Takes a user's high-level prompt and expands it into a comprehensive
specification with features, user stories, technical architecture,
acceptance criteria, and an ordered sprint plan.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from agents.base_agent import BaseAgent

logger = logging.getLogger("harness")


@dataclass
class Sprint:
    """A single sprint/feature unit in the plan."""

    id: int
    name: str
    description: str
    acceptance_criteria: list[str] = field(default_factory=list)
    files_to_create: list[str] = field(default_factory=list)
    files_to_modify: list[str] = field(default_factory=list)
    dependencies: list[int] = field(default_factory=list)
    complexity: str = "medium"  # "low" | "medium" | "high"


@dataclass
class PlanResult:
    """Result from the planner agent."""

    spec_text: str
    sprints: list[Sprint]
    tech_stack: list[str] = field(default_factory=list)
    total_features: int = 0


class PlannerAgent(BaseAgent):
    """Agent that generates a project spec and sprint plan from a user prompt.

    The planner:
    1. Analyzes the user's prompt
    2. Expands it into a full spec (overview, features, user stories, architecture)
    3. Produces a sprint_plan.json with ordered features and acceptance criteria
    4. Self-validates completeness before returning
    """

    def execute(self, **kwargs: Any) -> PlanResult:
        """Run the planner. See plan() for the primary interface."""
        return self.plan(kwargs.get("user_prompt", ""))

    def plan(self, user_prompt: str) -> PlanResult:
        """Generate a full spec and sprint plan from a user prompt.

        Args:
            user_prompt: The user's high-level project description.

        Returns:
            PlanResult with spec text and ordered sprint list.
        """
        logger.info(f"[planner] Generating plan for: {user_prompt[:100]}...")

        # Create a fresh session
        session = self.new_session(round_num=0)

        # Load system prompt
        system_prompt = self.load_prompt("planner_prompt")
        if not system_prompt:
            system_prompt = self._default_system_prompt()
        session.add_system(system_prompt)

        # Load spec template for reference
        spec_template = self.load_prompt("spec_template")

        # Build user message with the prompt and template
        user_message = f"""## User's Project Description

{user_prompt}

## Spec Output Format

{spec_template}

## Instructions

1. Analyze the project description above.
2. Generate a comprehensive specification following the format.
3. Then output a JSON sprint plan as a separate section.

First, write the full spec. Then, at the end, output the sprint plan as a JSON code block:

```json
{{
  "sprints": [
    {{
      "id": 1,
      "name": "...",
      "description": "...",
      "acceptance_criteria": ["..."],
      "files_to_create": ["..."],
      "files_to_modify": [],
      "dependencies": [],
      "complexity": "medium"
    }}
  ],
  "tech_stack": ["..."]
}}
```

Be thorough but practical. Each sprint should be independently implementable.
"""
        session.add_user(user_message)

        # Call LLM and get response
        response_text = self.run_tool_loop(max_iterations=10)

        # Parse the response
        result = self._parse_plan_response(response_text)

        # Self-validate
        result = self._validate_plan(result, user_prompt)

        logger.info(
            f"[planner] Plan complete: {len(result.sprints)} sprints, "
            f"{result.total_features} features"
        )
        return result

    def _parse_plan_response(self, text: str) -> PlanResult:
        """Parse the planner's response into a PlanResult."""
        # Extract sprint plan JSON
        sprints: list[Sprint] = []
        tech_stack: list[str] = []

        json_data = self.extract_json(text)
        if json_data and isinstance(json_data, dict):
            raw_sprints = json_data.get("sprints", [])
            tech_stack = json_data.get("tech_stack", [])
            for s in raw_sprints:
                sprints.append(
                    Sprint(
                        id=s.get("id", len(sprints) + 1),
                        name=s.get("name", "Unnamed"),
                        description=s.get("description", ""),
                        acceptance_criteria=s.get("acceptance_criteria", []),
                        files_to_create=s.get("files_to_create", []),
                        files_to_modify=s.get("files_to_modify", []),
                        dependencies=s.get("dependencies", []),
                        complexity=s.get("complexity", "medium"),
                    )
                )

        # Extract spec text (everything before the JSON block)
        spec_text = text
        # Try to separate spec from JSON
        import re

        json_block = re.search(r"```json\s*[\s\S]*?```", text)
        if json_block:
            spec_text = text[: json_block.start()].strip()
        else:
            # Try to find inline JSON
            brace_start = text.find('"sprints"')
            if brace_start > 0:
                # Go back to find the opening brace
                for i in range(brace_start, -1, -1):
                    if text[i] == "{":
                        spec_text = text[:i].strip()
                        break

        if not spec_text:
            spec_text = text

        return PlanResult(
            spec_text=spec_text,
            sprints=sprints,
            tech_stack=tech_stack,
            total_features=len(sprints),
        )

    def _validate_plan(self, result: PlanResult, user_prompt: str) -> PlanResult:
        """Self-validate the plan for completeness."""
        issues: list[str] = []

        if not result.sprints:
            issues.append("No sprints defined — creating a minimal sprint from the prompt")
            result.sprints.append(
                Sprint(
                    id=1,
                    name="Core Implementation",
                    description=user_prompt,
                    acceptance_criteria=["Application runs without errors", "Core features work as described"],
                    complexity="high",
                )
            )
            result.total_features = 1

        for sprint in result.sprints:
            if not sprint.acceptance_criteria:
                issues.append(f"Sprint {sprint.id} ({sprint.name}): no acceptance criteria")
                sprint.acceptance_criteria = [
                    f"Sprint {sprint.id} implementation is complete and functional"
                ]

        if issues:
            logger.warning(f"[planner] Validation issues: {issues}")

        return result

    def _default_system_prompt(self) -> str:
        """Fallback system prompt if the template file is missing."""
        return """You are the Planner agent for an autonomous development harness.

Your job is to take a user's project description and expand it into:
1. A comprehensive specification with:
   - Project overview and goals
   - Feature list with descriptions and user stories
   - Technical architecture (language, framework, dependencies)
   - Acceptance criteria per feature

2. A sprint plan as JSON with ordered features, each containing:
   - Feature name and description
   - Acceptance criteria (specific, testable)
   - Files to create or modify
   - Dependencies on other sprints
   - Complexity estimate

Rules:
- Be specific and actionable — the Generator agent will implement from your spec
- Each sprint should be independently implementable
- Include test criteria that can be verified programmatically
- Do NOT write implementation code — only produce the specification and plan
- Prefer simple, proven technologies unless the user specifies otherwise"""
