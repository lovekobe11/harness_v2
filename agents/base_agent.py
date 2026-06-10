"""Abstract base class for all Harness V2 agents.

Provides common functionality: LLM calls, tool dispatch loop,
JSON extraction, and prompt loading.
"""

from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from core.config import HarnessConfig
from core.llm_client import LLMClient, LLMResponse
from core.session import Session
from core.tools import ToolRegistry

logger = logging.getLogger("harness")

# Directory containing prompt templates
PROMPTS_DIR = Path(__file__).parent.parent / "prompts"


class BaseAgent(ABC):
    """Base class for Planner, Generator, and Evaluator agents.

    Handles:
    - LLM client access with per-agent model configuration
    - Tool dispatch loop (LLM calls tools, agent executes them)
    - JSON extraction from LLM responses
    - Prompt template loading
    - Session management (fresh session per invocation)
    """

    def __init__(
        self,
        name: str,
        config: HarnessConfig,
        llm_client: LLMClient,
        tools: ToolRegistry,
    ) -> None:
        self.name = name
        self.config = config
        self.llm = llm_client
        self.tools = tools
        self.session: Session | None = None

    def new_session(self, round_num: int = 0) -> Session:
        """Create a fresh session for this agent invocation."""
        self.session = Session(agent_name=self.name, round_num=round_num)
        return self.session

    def load_prompt(self, template_name: str, **kwargs: str) -> str:
        """Load a prompt template and fill in placeholders.

        Args:
            template_name: Name of the template file (without extension).
            **kwargs: Placeholder values to substitute.

        Returns:
            Rendered prompt string.
        """
        path = PROMPTS_DIR / f"{template_name}.md"
        if not path.exists():
            logger.warning(f"Prompt template not found: {path}")
            return ""

        template = path.read_text(encoding="utf-8")
        for key, value in kwargs.items():
            template = template.replace(f"{{{key}}}", value)
        return template

    def call_llm(
        self,
        messages: list[dict[str, str]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Call the LLM with this agent's model and settings.

        Args:
            messages: Messages to send. Uses session messages if None.
            temperature: Override temperature.
            max_tokens: Override max tokens.

        Returns:
            LLMResponse from the model.
        """
        if messages is None:
            if self.session is None:
                raise RuntimeError("No session and no messages provided")
            messages = self.session.messages

        return self.llm.chat(
            messages=messages,
            agent=self.name,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    def run_tool_loop(self, max_iterations: int = 50) -> str:
        """Run the agent's tool dispatch loop until completion.

        The LLM is called repeatedly. If the response contains a tool call
        (JSON with "tool" key), the tool is executed and the result is fed
        back. The loop ends when the LLM produces a non-tool response or
        max_iterations is reached.

        Args:
            max_iterations: Maximum number of tool call rounds.

        Returns:
            The final non-tool response from the LLM.
        """
        if self.session is None:
            raise RuntimeError("No active session")

        for iteration in range(max_iterations):
            # Check budget before each call
            if not self.llm.check_budget():
                return "BUDGET_EXCEEDED: Token budget limit reached."

            response = self.call_llm()
            content = response.content

            # Check if the response contains a tool call
            tool_call = self._extract_tool_call(content)
            if tool_call is None:
                # No tool call — this is the final response
                self.session.add_assistant(content)
                return content

            # Execute the tool
            tool_name = tool_call.get("tool", "")
            tool_args = tool_call.get("args", {})
            logger.debug(f"[{self.name}] Tool call: {tool_name}({tool_args})")

            tool_result = self.tools.execute(tool_name, **tool_args)

            # Feed tool result back to the LLM
            result_text = json.dumps(tool_result, indent=2, ensure_ascii=False)
            self.session.add_assistant(
                f"I'll use the {tool_name} tool.\n```json\n{json.dumps(tool_call)}\n```"
            )
            self.session.add_user(
                f"Tool result ({tool_name}):\n```json\n{result_text}\n```"
            )

        return "MAX_ITERATIONS: Tool loop reached maximum iterations."

    def _extract_tool_call(self, text: str) -> dict[str, Any] | None:
        """Extract a tool call from LLM response text.

        Looks for JSON objects with a "tool" key, either standalone
        or within markdown code blocks.

        Args:
            text: The LLM response text.

        Returns:
            Parsed tool call dict, or None if no tool call found.
        """
        # Try to find JSON with "tool" key in code blocks first
        code_block_pattern = re.compile(r"```(?:json)?\s*(\{[^`]*\"tool\"[^`]*\})\s*```", re.DOTALL)
        match = code_block_pattern.search(text)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass

        # Try to find standalone JSON with "tool" key
        json_pattern = re.compile(r"\{[^{}]*\"tool\"\s*:\s*\"[^\"]+\"[^{}]*\}", re.DOTALL)
        match = json_pattern.search(text)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass

        # Try to find nested JSON with "tool" key (with nested objects in args)
        # Use a more permissive pattern
        nested_pattern = re.compile(r"\{[^{}]*\"tool\"\s*:\s*\"[^\"]+\"[^{}]*\"args\"\s*:\s*\{.*?\}\s*\}", re.DOTALL)
        match = nested_pattern.search(text)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass

        # Last resort: find the outermost JSON object
        brace_depth = 0
        start = -1
        for i, char in enumerate(text):
            if char == "{":
                if brace_depth == 0:
                    start = i
                brace_depth += 1
            elif char == "}":
                brace_depth -= 1
                if brace_depth == 0 and start >= 0:
                    candidate = text[start : i + 1]
                    try:
                        parsed = json.loads(candidate)
                        if "tool" in parsed:
                            return parsed
                    except json.JSONDecodeError:
                        pass
                    start = -1

        return None

    @staticmethod
    def extract_json(text: str) -> dict[str, Any] | list | None:
        """Extract JSON from LLM response text.

        Handles markdown code blocks, standalone JSON, and embedded JSON.

        Args:
            text: The text to extract JSON from.

        Returns:
            Parsed JSON (dict or list), or None if extraction fails.
        """
        # Try code blocks first
        code_pattern = re.compile(r"```(?:json)?\s*([\s\S]*?)```")
        for match in code_pattern.finditer(text):
            try:
                return json.loads(match.group(1).strip())
            except json.JSONDecodeError:
                continue

        # Try the entire text
        try:
            return json.loads(text.strip())
        except json.JSONDecodeError:
            pass

        # Try to find any JSON object
        for pattern in [
            re.compile(r"\{[\s\S]*\}"),
            re.compile(r"\[[\s\S]*\]"),
        ]:
            match = pattern.search(text)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    continue

        return None

    @abstractmethod
    def execute(self, **kwargs: Any) -> Any:
        """Execute this agent's primary task.

        Each subclass implements its specific logic here.
        """
        ...
