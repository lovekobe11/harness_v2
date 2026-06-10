"""State machine for Harness V2.

Manages the harness lifecycle states and transitions with
JSON persistence for crash recovery.
"""

from __future__ import annotations

import json
import logging
import time
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger("harness")


class HarnessState(str, Enum):
    """States in the harness lifecycle."""

    INIT = "init"
    PLANNING = "planning"
    GENERATING = "generating"
    EVALUATING = "evaluating"
    COMPLETED = "completed"
    DONE = "done"
    ERROR = "error"


# Valid state transitions
_VALID_TRANSITIONS: dict[HarnessState, set[HarnessState]] = {
    HarnessState.INIT: {HarnessState.PLANNING, HarnessState.ERROR},
    HarnessState.PLANNING: {HarnessState.GENERATING, HarnessState.ERROR, HarnessState.DONE},
    HarnessState.GENERATING: {HarnessState.EVALUATING, HarnessState.ERROR, HarnessState.COMPLETED},
    HarnessState.EVALUATING: {HarnessState.GENERATING, HarnessState.COMPLETED, HarnessState.ERROR},
    HarnessState.COMPLETED: {HarnessState.GENERATING, HarnessState.DONE, HarnessState.ERROR},
    HarnessState.ERROR: {HarnessState.INIT, HarnessState.PLANNING, HarnessState.GENERATING,
                         HarnessState.EVALUATING, HarnessState.DONE},
    HarnessState.DONE: set(),  # Terminal state
}


class StateMachine:
    """Finite state machine for harness orchestration.

    Tracks current state, validates transitions, and persists
    state to JSON for crash recovery.
    """

    def __init__(self) -> None:
        self._state = HarnessState.INIT
        self._history: list[dict[str, Any]] = []
        self._round_num: int = 0
        self._sprint_index: int = 0
        self._scores: list[float] = []
        self._started_at: float = time.time()
        self._metadata: dict[str, Any] = {}

    @property
    def state(self) -> HarnessState:
        """Current state."""
        return self._state

    @property
    def round_num(self) -> int:
        """Current generator-evaluator iteration round."""
        return self._round_num

    @round_num.setter
    def round_num(self, value: int) -> None:
        self._round_num = value

    @property
    def sprint_index(self) -> int:
        """Current sprint index."""
        return self._sprint_index

    @sprint_index.setter
    def sprint_index(self, value: int) -> None:
        self._sprint_index = value

    @property
    def scores(self) -> list[float]:
        """Evaluator scores from each round."""
        return self._scores

    def add_score(self, score: float) -> None:
        """Record an evaluator score."""
        self._scores.append(score)

    def transition(self, to_state: HarnessState, reason: str = "") -> bool:
        """Transition to a new state.

        Args:
            to_state: The target state.
            reason: Reason for the transition.

        Returns:
            True if transition was valid and executed.

        Raises:
            ValueError: If the transition is invalid.
        """
        if to_state not in _VALID_TRANSITIONS.get(self._state, set()):
            # Allow transition to ERROR from any state
            if to_state == HarnessState.ERROR:
                pass  # Always allowed
            else:
                raise ValueError(
                    f"Invalid transition: {self._state.value} -> {to_state.value}"
                )

        from_state = self._state
        self._state = to_state

        event = {
            "from": from_state.value,
            "to": to_state.value,
            "reason": reason,
            "timestamp": time.time(),
            "round": self._round_num,
            "sprint": self._sprint_index,
        }
        self._history.append(event)

        logger.debug(f"State: {from_state.value} -> {to_state.value} ({reason})")
        return True

    def reset_round(self) -> None:
        """Reset round counter for a new sprint."""
        self._round_num = 0
        self._scores = []

    def next_round(self) -> int:
        """Increment and return the round number."""
        self._round_num += 1
        return self._round_num

    def is_converging(self, window: int = 2, min_improvement: float = 0.05) -> bool:
        """Check if scores are converging (diminishing returns).

        Args:
            window: Number of recent rounds to check.
            min_improvement: Minimum score improvement to continue.

        Returns:
            True if improvement has stalled below threshold.
        """
        if len(self._scores) < window + 1:
            return False

        recent = self._scores[-(window + 1):]
        improvements = [recent[i + 1] - recent[i] for i in range(len(recent) - 1)]
        return all(imp < min_improvement for imp in improvements)

    # ── Persistence ───────────────────────────────────────────────────

    def save(self, path: str | Path) -> None:
        """Save state machine to a JSON file."""
        path = Path(path)
        data = {
            "state": self._state.value,
            "round_num": self._round_num,
            "sprint_index": self._sprint_index,
            "scores": self._scores,
            "started_at": self._started_at,
            "history": self._history,
            "metadata": self._metadata,
        }
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> StateMachine:
        """Load state machine from a JSON file."""
        path = Path(path)
        data = json.loads(path.read_text(encoding="utf-8"))

        sm = cls()
        sm._state = HarnessState(data["state"])
        sm._round_num = data.get("round_num", 0)
        sm._sprint_index = data.get("sprint_index", 0)
        sm._scores = data.get("scores", [])
        sm._started_at = data.get("started_at", time.time())
        sm._history = data.get("history", [])
        sm._metadata = data.get("metadata", {})
        return sm

    def set_metadata(self, key: str, value: Any) -> None:
        """Set a metadata value."""
        self._metadata[key] = value

    def get_metadata(self, key: str, default: Any = None) -> Any:
        """Get a metadata value."""
        return self._metadata.get(key, default)

    def to_dict(self) -> dict[str, Any]:
        """Export state as a dictionary."""
        return {
            "state": self._state.value,
            "round_num": self._round_num,
            "sprint_index": self._sprint_index,
            "scores": self._scores,
            "started_at": self._started_at,
            "elapsed_seconds": time.time() - self._started_at,
            "history_count": len(self._history),
            "metadata": self._metadata,
        }
