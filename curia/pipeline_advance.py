"""Stage advancement — mutate a Task after its stage succeeds.

Kept beside pipeline.py (pure, no I/O) so it is unit-testable. Approval is
per-stage: advancing clears `approved_at` so the next gate (notably `deploy`)
requires a fresh board sign-off.
"""

from __future__ import annotations

from .board import Task
from .pipeline import next_stage, role_for_stage


def advance_after_success(task: Task) -> None:
    ns = next_stage(task.stage)
    task.approved_at = None  # approval does not carry across stages
    if ns is None:
        task.status = "done"
    else:
        task.stage = ns
        task.role = role_for_stage(ns, task.track)
        task.status = "in-progress"
