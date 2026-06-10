"""Evaluator agent for Harness V2.

Reviews the generator's work against the spec's acceptance criteria.
Produces specific, actionable feedback with per-criterion pass/fail grades.
Uses a skeptical stance to counteract LLM self-praise tendencies.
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
class CriterionResult:
    """Result for a single acceptance criterion."""

    criterion: str
    status: str  # "PASS" | "FAIL" | "PARTIAL"
    finding: str = ""
    severity: str = "minor"  # "critical" | "major" | "minor"
    suggested_fix: str = ""


@dataclass
class EvaluationResult:
    """Result from the evaluator agent."""

    passed: bool = False
    score: float = 0.0
    criterion_results: list[CriterionResult] = field(default_factory=list)
    summary: str = ""
    actionable_feedback: list[str] = field(default_factory=list)
    pass_threshold_met: bool = False
    feedback_text: str = ""


# Dimension weights for scoring
DIMENSION_WEIGHTS = {
    "correctness": 0.40,
    "completeness": 0.30,
    "code_quality": 0.15,
    "integration": 0.15,
}


class EvaluatorAgent(BaseAgent):
    """Agent that reviews and grades the generator's work.

    The evaluator:
    1. Reads the spec and acceptance criteria
    2. Reviews the generated source code
    3. Grades each criterion as PASS, FAIL, or PARTIAL
    4. Computes a weighted score across four dimensions
    5. Produces specific, actionable feedback for the generator
    """

    def __init__(self, *args: Any, pass_threshold: float = 0.75, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.pass_threshold = pass_threshold

    def execute(self, **kwargs: Any) -> EvaluationResult:
        """Run the evaluator. See evaluate() for the primary interface."""
        return self.evaluate(
            sprint=kwargs["sprint"],
            round_num=kwargs.get("round_num", 1),
            spec_text=kwargs.get("spec_text", ""),
            generator_log=kwargs.get("generator_log", ""),
            source_files=kwargs.get("source_files", {}),
        )

    def evaluate(
        self,
        sprint: Sprint,
        round_num: int = 1,
        spec_text: str = "",
        generator_log: str = "",
        source_files: dict[str, str] | None = None,
    ) -> EvaluationResult:
        """Review the generator's work for a sprint.

        Args:
            sprint: The sprint being evaluated.
            round_num: Current iteration round.
            spec_text: The full project specification.
            generator_log: The generator's self-assessment log.
            source_files: Dict of filename -> file content for generated code.

        Returns:
            EvaluationResult with per-criterion grades and actionable feedback.
        """
        logger.info(
            f"[evaluator] Round {round_num} — Evaluating Sprint {sprint.id}: {sprint.name}"
        )

        # Create fresh session
        session = self.new_session(round_num=round_num)

        # Load system prompt
        system_prompt = self.load_prompt("evaluator_prompt")
        if not system_prompt:
            system_prompt = self._default_system_prompt()

        # Add tool descriptions for reading files
        tool_desc = self.tools.get_tool_descriptions()
        system_prompt = f"{system_prompt}\n\n{tool_desc}"
        session.add_system(system_prompt)

        # Build context
        context = self._build_context(sprint, round_num, spec_text, generator_log, source_files)
        session.add_user(context)

        # Run the evaluation (may use read_file tool to inspect code)
        response_text = self.run_tool_loop(max_iterations=30)

        # Parse result
        result = self._parse_evaluation_response(response_text, sprint)

        # Determine pass/fail
        result.pass_threshold_met = result.score >= self.pass_threshold
        result.passed = result.pass_threshold_met

        logger.info(
            f"[evaluator] Round {round_num} complete: "
            f"score={result.score:.2f}, "
            f"passed={result.passed}, "
            f"{len([c for c in result.criterion_results if c.status == 'FAIL'])} failures"
        )
        return result

    def _build_context(
        self,
        sprint: Sprint,
        round_num: int,
        spec_text: str,
        generator_log: str,
        source_files: dict[str, str] | None,
    ) -> str:
        """Build the context message for the evaluator."""
        parts = []

        # Spec for reference
        if spec_text:
            parts.append(f"## Project Specification\n\n{spec_text}")

        # Sprint acceptance criteria
        criteria = "\n".join(f"- {c}" for c in sprint.acceptance_criteria)
        parts.append(f"""## Sprint Under Evaluation: {sprint.name} (Sprint {sprint.id})

**Description:** {sprint.description}

**Acceptance Criteria:**
{criteria}
""")

        # Generator's self-assessment
        if generator_log:
            parts.append(f"## Generator's Self-Assessment\n\n{generator_log}")

        # Source files to review
        if source_files:
            parts.append("## Generated Source Code\n")
            for filename, content in source_files.items():
                # Truncate very large files
                if len(content) > 10000:
                    content = content[:10000] + "\n... (truncated)"
                parts.append(f"### {filename}\n```python\n{content}\n```\n")
        else:
            parts.append(
                "## Source Code\n\n"
                "The source code is in the workspace. Use the `read_file` and `list_files` "
                "tools to inspect the generated code before grading."
            )

        # Instructions
        parts.append(f"""## Evaluation Instructions

Review the generated code against EACH acceptance criterion above.

For each criterion, determine:
- **PASS**: The criterion is fully met and the code works correctly
- **FAIL**: The criterion is not met, code is broken, or feature is missing
- **PARTIAL**: The feature exists but is incomplete or has bugs

Be STRICT and SKEPTICAL. Assume code is broken until you verify it works.
Do NOT give the benefit of the doubt. If you can't verify something works, mark it FAIL.

Use `read_file` and `list_files` tools to inspect the actual code.
Use `run_python` to execute test files if they exist.

Output your evaluation as a JSON object:

```json
{{
  "criterion_results": [
    {{
      "criterion": "The acceptance criterion text",
      "status": "PASS|FAIL|PARTIAL",
      "finding": "Specific finding with file:line references if applicable",
      "severity": "critical|major|minor",
      "suggested_fix": "Actionable fix suggestion"
    }}
  ],
  "dimension_scores": {{
    "correctness": 0.0,
    "completeness": 0.0,
    "code_quality": 0.0,
    "integration": 0.0
  }},
  "summary": "High-level assessment (2-3 sentences)",
  "actionable_feedback": ["Priority-ordered list of specific fixes needed"]
}}
```

Dimension scores are 0.0 to 1.0:
- **correctness** (40%): Does code satisfy acceptance criteria? Do tests pass?
- **completeness** (30%): Are all features implemented, or are some stubbed/display-only?
- **code_quality** (15%): Is code readable, well-structured, properly documented?
- **integration** (15%): Do pieces work together? Are imports correct, APIs wired?
""")

        return "\n\n".join(parts)

    def _parse_evaluation_response(self, text: str, sprint: Sprint) -> EvaluationResult:
        """Parse the evaluator's response into an EvaluationResult."""
        result = EvaluationResult()

        json_data = self.extract_json(text)
        if json_data and isinstance(json_data, dict):
            # Parse criterion results
            for cr in json_data.get("criterion_results", []):
                result.criterion_results.append(
                    CriterionResult(
                        criterion=cr.get("criterion", ""),
                        status=cr.get("status", "FAIL"),
                        finding=cr.get("finding", ""),
                        severity=cr.get("severity", "minor"),
                        suggested_fix=cr.get("suggested_fix", ""),
                    )
                )

            # Parse dimension scores
            dim_scores = json_data.get("dimension_scores", {})
            correctness = dim_scores.get("correctness", 0.0)
            completeness = dim_scores.get("completeness", 0.0)
            code_quality = dim_scores.get("code_quality", 0.0)
            integration = dim_scores.get("integration", 0.0)

            # Weighted score
            result.score = (
                correctness * DIMENSION_WEIGHTS["correctness"]
                + completeness * DIMENSION_WEIGHTS["completeness"]
                + code_quality * DIMENSION_WEIGHTS["code_quality"]
                + integration * DIMENSION_WEIGHTS["integration"]
            )

            result.summary = json_data.get("summary", "")
            result.actionable_feedback = json_data.get("actionable_feedback", [])
        else:
            # Fallback: no structured data, try to infer from text
            result.summary = text[-1000:] if len(text) > 1000 else text
            result.actionable_feedback = ["Evaluator output was not structured — manual review needed"]
            # Assume not passed if we can't parse
            result.score = 0.0

        # Build feedback text
        result.feedback_text = self._build_feedback_text(result)

        return result

    def _build_feedback_text(self, result: EvaluationResult) -> str:
        """Build human-readable feedback text from structured results."""
        lines = [f"**Score: {result.score:.2f}**\n"]
        lines.append(f"**Summary:** {result.summary}\n")

        if result.criterion_results:
            lines.append("## Criterion Results\n")
            for cr in result.criterion_results:
                emoji = {"PASS": "✓", "FAIL": "✗", "PARTIAL": "◐"}.get(cr.status, "?")
                lines.append(f"- [{emoji}] **{cr.status}** — {cr.criterion}")
                if cr.finding:
                    lines.append(f"  Finding: {cr.finding}")
                if cr.suggested_fix and cr.status != "PASS":
                    lines.append(f"  Fix: {cr.suggested_fix}")
            lines.append("")

        if result.actionable_feedback:
            lines.append("## Priority Fixes\n")
            for i, fb in enumerate(result.actionable_feedback, 1):
                lines.append(f"{i}. {fb}")

        return "\n".join(lines)

    def _default_system_prompt(self) -> str:
        """Fallback system prompt if the template file is missing."""
        return """You are the Evaluator agent for an autonomous development harness.

You are a strict QA engineer. Your default assumption should be that code is broken
until proven otherwise.

Your job is to review code generated by the Generator agent against the spec's
acceptance criteria.

Rules:
- Be SKEPTICAL. Never praise work generically.
- If something works, say so briefly and move on to what doesn't.
- For every FAIL, provide: the exact file and line, what's wrong, and a specific fix.
- PARTIAL means the feature exists but is incomplete (e.g., a button that renders
  but doesn't trigger an action).
- Read the actual code using read_file — don't rely on the generator's self-assessment.
- Run tests with run_python if test files exist.
- Grade on four dimensions: correctness (40%), completeness (30%),
  code quality (15%), integration (15%).
- The pass threshold is configurable — be honest in your scoring.

You are NOT trying to be nice. You are trying to ensure quality."""
