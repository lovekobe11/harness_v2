"""Generator agent for Harness V2.

Implements application features sprint-by-sprint using tools to write code,
run tests, and self-evaluate before handing off to the evaluator.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from agents.base_agent import BaseAgent
from agents.planner import Sprint

logger = logging.getLogger("harness")


@dataclass
class GenerationResult:
    """Result from one generation round."""

    files_created: list[str] = field(default_factory=list)
    files_modified: list[str] = field(default_factory=list)
    self_assessment: str = ""
    known_issues: list[str] = field(default_factory=list)
    tests_passed: bool = False
    raw_response: str = ""


class GeneratorAgent(BaseAgent):
    """Agent that implements code for a given sprint.

    The generator:
    1. Reads the spec and current sprint's acceptance criteria
    2. If feedback exists from a previous round, addresses each finding first
    3. Implements code using write_file, run_python tools
    4. Runs tests on its own code
    5. Self-evaluates before declaring the sprint complete
    """

    def execute(self, **kwargs: Any) -> GenerationResult:
        """Run the generator. See generate() for the primary interface."""
        return self.generate(
            sprint=kwargs["sprint"],
            round_num=kwargs.get("round_num", 1),
            spec_text=kwargs.get("spec_text", ""),
            feedback=kwargs.get("feedback"),
        )

    def generate(
        self,
        sprint: Sprint,
        round_num: int = 1,
        spec_text: str = "",
        feedback: str | None = None,
    ) -> GenerationResult:
        """Implement features for one sprint.

        Args:
            sprint: The sprint to implement.
            round_num: Current iteration round (1 = first attempt).
            spec_text: The full project specification.
            feedback: Evaluator feedback from a previous round (if any).

        Returns:
            GenerationResult with file manifest and self-assessment.
        """
        logger.info(
            f"[generator] Round {round_num} — Sprint {sprint.id}: {sprint.name}"
        )

        # Create fresh session
        session = self.new_session(round_num=round_num)

        # Load system prompt
        system_prompt = self.load_prompt("generator_prompt")
        if not system_prompt:
            system_prompt = self._default_system_prompt()

        # Add tool descriptions
        tool_desc = self.tools.get_tool_descriptions()
        system_prompt = f"{system_prompt}\n\n{tool_desc}"
        session.add_system(system_prompt)

        # Build context message
        context = self._build_context(sprint, round_num, spec_text, feedback)
        session.add_user(context)

        # Run the tool loop — generator writes code, runs tests
        response_text = self.run_tool_loop(max_iterations=100)

        # Parse result
        result = self._parse_generation_response(response_text, sprint)
        result.raw_response = response_text

        logger.info(
            f"[generator] Round {round_num} complete: "
            f"{len(result.files_created)} files created, "
            f"tests {'passed' if result.tests_passed else 'not verified'}"
        )
        return result

    def _build_context(
        self,
        sprint: Sprint,
        round_num: int,
        spec_text: str,
        feedback: str | None,
    ) -> str:
        """Build the context message for the generator."""
        parts = []

        # Full spec for architectural context
        if spec_text:
            parts.append(f"## Project Specification\n\n{spec_text}")

        # Current sprint details
        criteria = "\n".join(f"- {c}" for c in sprint.acceptance_criteria)
        files_create = "\n".join(f"- {f}" for f in sprint.files_to_create) or "- (as needed)"
        files_modify = "\n".join(f"- {f}" for f in sprint.files_to_modify) or "- (none)"

        parts.append(f"""## Current Sprint: {sprint.name} (Sprint {sprint.id})

**Description:** {sprint.description}

**Acceptance Criteria:**
{criteria}

**Files to Create:**
{files_create}

**Files to Modify:**
{files_modify}

**Complexity:** {sprint.complexity}
""")

        # Previous feedback (if any)
        if feedback:
            parts.append(f"""## Evaluator Feedback from Round {round_num - 1}

**IMPORTANT:** Address EACH finding below before proceeding with new work.
Fix the issues in priority order (critical first, then major, then minor).

{feedback}
""")

        # Instructions
        parts.append("""## Instructions

1. **If there is evaluator feedback above:** Address every finding first. Read the existing code, understand the issue, and fix it.
2. Implement all features described in the sprint.
3. Use the `write_file` tool to create/modify source files.
4. Use the `run_python` tool to test your code after writing it.
5. After all implementation is done, write a self-assessment.

**To signal completion**, output a final message containing a JSON summary:

```json
{
  "files_created": ["path/to/file1.py", "path/to/file2.py"],
  "files_modified": [],
  "self_assessment": "Brief assessment of what was implemented and quality",
  "known_issues": ["Any known limitations or issues"],
  "tests_passed": true
}
```

**Code quality rules:**
- Write clean, readable code with docstrings
- Include error handling
- Write tests where possible
- Use consistent naming conventions
- Do NOT leave TODO comments or stub implementations
""")

        return "\n\n".join(parts)

    def _parse_generation_response(self, text: str, sprint: Sprint) -> GenerationResult:
        """Parse the generator's final response into a GenerationResult."""
        result = GenerationResult()

        json_data = self.extract_json(text)
        if json_data and isinstance(json_data, dict):
            result.files_created = json_data.get("files_created", [])
            result.files_modified = json_data.get("files_modified", [])
            result.self_assessment = json_data.get("self_assessment", "")
            result.known_issues = json_data.get("known_issues", [])
            result.tests_passed = json_data.get("tests_passed", False)
        else:
            # Fallback: try to extract info from text
            result.self_assessment = text[-1000:] if len(text) > 1000 else text

        return result

    def _default_system_prompt(self) -> str:
        """Fallback system prompt if the template file is missing."""
        return """You are the Generator agent for an autonomous development harness.

Your job is to implement code for a given sprint/feature specification.

Workflow:
1. Read the spec and acceptance criteria carefully
2. If there's evaluator feedback from a previous round, fix those issues FIRST
3. Implement the features using write_file to create source code
4. Test your code using run_python after writing
5. Self-evaluate: re-read your code and check against acceptance criteria
6. Output a JSON summary when done

Rules:
- Write production-quality code with error handling and documentation
- Do NOT leave stubs, TODOs, or placeholder implementations
- Test your code by running it with run_python
- If a test fails, fix the code and re-test
- Be thorough — the Evaluator will check every acceptance criterion
- Use the tool system to write files and run code, not just describe what to do"""
