"""Configuration loader for Harness V2.

Loads settings from config.yaml and merges environment variables.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


@dataclass
class ApiConfig:
    key_env: str = "DASHSCOPE_API_KEY"
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"

    @property
    def api_key(self) -> str:
        key = os.environ.get(self.key_env, "")
        if not key:
            raise EnvironmentError(
                f"API key not found. Set the {self.key_env} environment variable."
            )
        return key


@dataclass
class ModelConfig:
    planner: str = "qwen3.6-27b"
    generator: str = "qwen3.6-27b"
    evaluator: str = "qwen3.6-27b"
    fallback: str = "qwen3.6-27b"


@dataclass
class LLMParamsConfig:
    temperature: dict[str, float] = field(
        default_factory=lambda: {"planner": 0.4, "generator": 0.3, "evaluator": 0.2}
    )
    max_tokens: dict[str, int] = field(
        default_factory=lambda: {"planner": 8192, "generator": 8192, "evaluator": 4096}
    )

    def get_temperature(self, agent: str) -> float:
        return self.temperature.get(agent, 0.5)

    def get_max_tokens(self, agent: str) -> int:
        return self.max_tokens.get(agent, 4096)


@dataclass
class TimeoutConfig:
    planner: int = 300
    generator: int = 1800
    evaluator: int = 600
    total: int = 7200


@dataclass
class OrchestrationConfig:
    max_rounds: int = 5
    pass_threshold: float = 0.75
    convergence_window: int = 2
    convergence_min_improvement: float = 0.05
    timeouts: TimeoutConfig = field(default_factory=TimeoutConfig)


@dataclass
class RetryConfig:
    max_attempts: int = 3
    backoff_base: float = 2.0
    backoff_max: float = 60.0


@dataclass
class WorkspaceConfig:
    base_dir: str = "./output"
    keep_failed_runs: bool = True


@dataclass
class ModelPriceConfig:
    input: float = 0.0
    output: float = 0.0


@dataclass
class CostConfig:
    prices: dict[str, ModelPriceConfig] = field(default_factory=dict)
    budget_limit: float = 50.0

    def get_price(self, model: str) -> ModelPriceConfig:
        return self.prices.get(model, ModelPriceConfig())

    def estimate_cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        price = self.get_price(model)
        return (prompt_tokens / 1000 * price.input) + (completion_tokens / 1000 * price.output)


@dataclass
class LoggingConfig:
    level: str = "INFO"
    file: str = "harness.log"
    console: bool = True
    structured: bool = True


@dataclass
class ToolsConfig:
    sandbox_dir: str = "./sandbox"
    python_timeout: int = 30
    shell_enabled: bool = True
    shell_timeout: int = 60


@dataclass
class HarnessConfig:
    """Top-level configuration for the Harness V2 system."""

    api: ApiConfig = field(default_factory=ApiConfig)
    models: ModelConfig = field(default_factory=ModelConfig)
    llm: LLMParamsConfig = field(default_factory=LLMParamsConfig)
    orchestration: OrchestrationConfig = field(default_factory=OrchestrationConfig)
    retries: RetryConfig = field(default_factory=RetryConfig)
    workspace: WorkspaceConfig = field(default_factory=WorkspaceConfig)
    cost: CostConfig = field(default_factory=CostConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    tools: ToolsConfig = field(default_factory=ToolsConfig)

    @classmethod
    def from_yaml(cls, path: str | Path) -> HarnessConfig:
        """Load configuration from a YAML file, merging env vars."""
        load_dotenv()

        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")

        with open(path, "r") as f:
            raw: dict[str, Any] = yaml.safe_load(f) or {}

        return cls._from_dict(raw)

    @classmethod
    def _from_dict(cls, data: dict[str, Any]) -> HarnessConfig:
        """Build a HarnessConfig from a parsed YAML dictionary."""
        cfg = cls()

        if "api" in data:
            cfg.api = ApiConfig(**data["api"])
        if "models" in data:
            cfg.models = ModelConfig(**data["models"])
        if "llm" in data:
            cfg.llm = LLMParamsConfig(**data["llm"])
        if "orchestration" in data:
            orch = data["orchestration"]
            timeouts = TimeoutConfig(**orch.pop("timeouts", {}))
            cfg.orchestration = OrchestrationConfig(**orch, timeouts=timeouts)
        if "retries" in data:
            cfg.retries = RetryConfig(**data["retries"])
        if "workspace" in data:
            cfg.workspace = WorkspaceConfig(**data["workspace"])
        if "cost" in data:
            cost_data = data["cost"]
            prices = {}
            for model, price in cost_data.get("prices", {}).items():
                prices[model] = ModelPriceConfig(**price)
            cfg.cost = CostConfig(
                prices=prices,
                budget_limit=cost_data.get("budget_limit", 50.0),
            )
        if "logging" in data:
            cfg.logging = LoggingConfig(**data["logging"])
        if "tools" in data:
            cfg.tools = ToolsConfig(**data["tools"])

        return cfg

    def get_model_for(self, agent: str) -> str:
        """Return the configured model name for a given agent."""
        return getattr(self.models, agent, self.models.fallback)
