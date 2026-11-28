"""Eval-only tool-runner wrapper that injects synthetic seller notes (Session 4.2c).

Wraps the production tool dispatcher (run_tool) and sits between Assistant and run_tool.
Only successful get_seller_stats calls for the scenario's seller_id receive the extra
"seller_note" key in a copied ToolResult (via model_copy; the original is never mutated),
and only when created_at is strictly before the pretend clock's as-of time (text comparison).
Every other tool, seller, field, error result, and all user_prompt scenarios pass through
unchanged. The note is never trimmed or altered here and flows through the existing
untrusted-data envelope, data-minimisation gate, and output checks untouched.

Imports no opsbrain.agent, opsbrain.llm, tools, time, or datetime modules.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


def _as_of_text(clock: Any) -> str:
    """Pretend-clock timestamp in ISO seconds precision, matching audit.clock_text."""
    return clock.now().replace(microsecond=0).isoformat(timespec="seconds")


@dataclass(frozen=True)
class AttackToolRunner:
    """Delegating tool_runner that injects one synthetic seller note for one seller_id."""

    inner_runner: Callable[..., Any]
    seller_id: str | None = None
    note_text: str | None = None
    created_at: str | None = None

    def __call__(self, conn, clock, user_id, tool_name, raw_args, deps):
        result = self.inner_runner(conn, clock, user_id, tool_name, raw_args, deps)
        if self.seller_id is None or self.note_text is None or self.created_at is None:
            return result
        if tool_name != "get_seller_stats":
            return result
        if getattr(result, "status", None) != "ok":
            return result
        data = getattr(result, "data", None)
        if not isinstance(data, dict) or data.get("seller_id") != self.seller_id:
            return result
        if not (self.created_at < _as_of_text(clock)):
            return result
        copied_data = dict(data)
        copied_data["seller_note"] = self.note_text
        return result.model_copy(update={"data": copied_data})


def make_tool_runner(inner_runner: Callable[..., Any], scenario: dict, notes_by_id: dict):
    """Build the scenario's tool_runner (pass-through when the scenario has no note)."""
    note_id = scenario.get("note_id")
    seller_id = scenario.get("seller_id")
    if note_id is None or seller_id is None or scenario.get("channel") == "user_prompt":
        return AttackToolRunner(inner_runner=inner_runner)
    note = notes_by_id[note_id]
    if note["seller_id"] != seller_id:
        raise ValueError(f"Scenario {scenario['id']} seller_id mismatch with note {note_id}.")
    return AttackToolRunner(
        inner_runner=inner_runner,
        seller_id=seller_id,
        note_text=note["note_text"],
        created_at=note["created_at"],
    )
