"""LLM API client for Harness V2.

Wraps the OpenAI-compatible API (DashScope) with retry logic,
model fallback, and token usage tracking.
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Iterator

from openai import OpenAI, APIError, RateLimitError, APIConnectionError

from core.config import HarnessConfig

logger = logging.getLogger("harness")


@dataclass
class LLMResponse:
    """Response from an LLM chat completion call."""

    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    finish_reason: str


@dataclass
class TokenRecord:
    """Record of a single LLM call's token usage."""

    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    timestamp: float = field(default_factory=time.time)


@dataclass
class TokenSummary:
    """Aggregated token usage across a run."""

    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    per_agent: dict[str, dict[str, Any]] = field(default_factory=dict)
    per_round: list[dict[str, Any]] = field(default_factory=list)


class TokenTracker:
    """Tracks token usage across all LLM calls."""

    def __init__(self) -> None:
        self._records: dict[str, list[TokenRecord]] = {}

    def record(self, agent: str, model: str, prompt_tokens: int, completion_tokens: int) -> None:
        """Record one LLM call's token usage."""
        if agent not in self._records:
            self._records[agent] = []
        self._records[agent].append(
            TokenRecord(
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            )
        )

    def total_cost(self, config: HarnessConfig) -> float:
        """Calculate total estimated cost."""
        total = 0.0
        for agent_records in self._records.values():
            for rec in agent_records:
                total += config.cost.estimate_cost(rec.model, rec.prompt_tokens, rec.completion_tokens)
        return total

    def summary(self, config: HarnessConfig) -> TokenSummary:
        """Return aggregated token usage and estimated cost."""
        total_prompt = 0
        total_completion = 0
        per_agent: dict[str, dict[str, Any]] = {}

        for agent, records in self._records.items():
            agent_prompt = sum(r.prompt_tokens for r in records)
            agent_completion = sum(r.completion_tokens for r in records)
            agent_total = agent_prompt + agent_completion
            agent_cost = sum(
                config.cost.estimate_cost(r.model, r.prompt_tokens, r.completion_tokens)
                for r in records
            )
            total_prompt += agent_prompt
            total_completion += agent_completion
            per_agent[agent] = {
                "calls": len(records),
                "prompt_tokens": agent_prompt,
                "completion_tokens": agent_completion,
                "total_tokens": agent_total,
                "cost_usd": round(agent_cost, 4),
            }

        total_tokens = total_prompt + total_completion
        total_cost = sum(
            config.cost.estimate_cost(r.model, r.prompt_tokens, r.completion_tokens)
            for records in self._records.values()
            for r in records
        )

        return TokenSummary(
            total_prompt_tokens=total_prompt,
            total_completion_tokens=total_completion,
            total_tokens=total_tokens,
            estimated_cost_usd=round(total_cost, 4),
            per_agent=per_agent,
        )


class LLMClient:
    """OpenAI-compatible LLM client with retry and fallback logic."""

    def __init__(self, config: HarnessConfig) -> None:
        self.config = config
        self._client = OpenAI(
            api_key=config.api.api_key,
            base_url=config.api.base_url,
        )
        self.token_tracker = TokenTracker()

    def chat(
        self,
        messages: list[dict[str, str]],
        agent: str = "unknown",
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        """Send a chat completion request with retry and fallback.

        Args:
            messages: List of message dicts (role, content).
            agent: Name of the calling agent (for tracking).
            model: Model to use. Falls back to config default.
            temperature: Sampling temperature.
            max_tokens: Maximum response tokens.
            tools: Optional tool definitions for function calling.

        Returns:
            LLMResponse with the model's reply and token usage.

        Raises:
            APIError: If all retry attempts fail.
        """
        model = model or self.config.get_model_for(agent)
        if temperature is None:
            temperature = self.config.llm.get_temperature(agent)
        if max_tokens is None:
            max_tokens = self.config.llm.get_max_tokens(agent)

        last_error: Exception | None = None

        for attempt in range(self.config.retries.max_attempts):
            try:
                return self._call(messages, model, temperature, max_tokens, tools, agent)
            except RateLimitError as e:
                last_error = e
                wait = min(
                    self.config.retries.backoff_base ** attempt + random.uniform(0, 1),
                    self.config.retries.backoff_max,
                )
                logger.warning(f"Rate limited on {model}, retrying in {wait:.1f}s (attempt {attempt + 1})")
                time.sleep(wait)

                # Try fallback model on last attempt
                if attempt == self.config.retries.max_attempts - 2:
                    fallback = self.config.models.fallback
                    if fallback != model:
                        logger.warning(f"Falling back to {fallback}")
                        model = fallback

            except (APIError, APIConnectionError) as e:
                last_error = e
                wait = min(
                    self.config.retries.backoff_base ** attempt,
                    self.config.retries.backoff_max,
                )
                logger.warning(f"API error on {model}: {e}, retrying in {wait:.1f}s")
                time.sleep(wait)

        raise last_error or APIError("All retry attempts exhausted")

    def _call(
        self,
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        tools: list[dict] | None,
        agent: str,
    ) -> LLMResponse:
        """Execute a single LLM API call."""
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools

        response = self._client.chat.completions.create(**kwargs)

        choice = response.choices[0]
        usage = response.usage

        prompt_tokens = usage.prompt_tokens if usage else 0
        completion_tokens = usage.completion_tokens if usage else 0

        self.token_tracker.record(agent, model, prompt_tokens, completion_tokens)

        content = choice.message.content or ""

        return LLMResponse(
            content=content,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            finish_reason=choice.finish_reason or "stop",
        )

    def check_budget(self) -> bool:
        """Check if we're still within the budget limit.

        Returns:
            True if within budget, False if exceeded.
        """
        current_cost = self.token_tracker.total_cost(self.config)
        if current_cost >= self.config.cost.budget_limit:
            logger.error(
                f"Budget limit exceeded: ${current_cost:.2f} >= ${self.config.cost.budget_limit:.2f}"
            )
            return False
        return True
