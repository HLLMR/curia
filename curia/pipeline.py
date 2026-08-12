"""Pipeline logic — the pure decisions Foreman makes.

Everything here is a pure function over Task objects (no I/O, no subprocess), so
it is directly and honestly testable: stage->role mapping, stage advancement,
next-task selection, the approval-gate decision, and budget accounting.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass

from .board import STAGES, Task

# Each stage is run by exactly one role, each a Foreman-owned `.claude/agents/*.md`
# file. `spec` uses `foreman-architect` (a lean, read-only spec role) rather than
# the heavy pre-existing FleetView `architect.md` — the latter runs in plan mode
# habits and orphans its output to a plan file instead of the task body.
#
# Keyed by TRACK (board.TRACKS): the 4 stage KEYS (spec/build/review/deploy) are
# unchanged across every track — a track maps different ROLES onto the same
# slots. `marketing` reuses the identical stage machinery (STAGE_ORDER,
# next_stage, gate_reason) with reader-facing roles (brief/draft/edit/publish),
# never new stage strings.
STAGE_ROLE: dict[str, dict[str, str]] = {
    "code": {
        "spec": "foreman-architect",
        "build": "builder",
        "review": "reviewer",
        "deploy": "ops",
    },
    "marketing": {
        "spec": "strategist",
        "build": "copywriter",
        "review": "editor",
        "deploy": "publisher",
    },
}

# Per-stage Claude Code permission mode. `plan` is NEVER used (it orphans output
# to a plan file). Two shapes:
#   - spec: `default` — read + reason + brain, produces the spec as its response;
#     no need to execute, so the read-only sandbox is fine.
#   - build/review/deploy: `bypassPermissions` — must run commands (build writes
#     the change; review runs tests to verify empirically; deploy runs the ops
#     verify). Safe because every live run is confined to a per-task worktree,
#     and only WRITING_STAGES are allowed to KEEP changes (see below) — any edit
#     a non-writing stage makes is discarded and flagged.
STAGE_PERMISSION: dict[str, dict[str, str]] = {
    "code": {
        "spec": "default",
        "build": "bypassPermissions",
        "review": "bypassPermissions",
        "deploy": "bypassPermissions",
    },
    "marketing": {
        "spec": "default",
        "build": "bypassPermissions",
        "review": "bypassPermissions",
        "deploy": "bypassPermissions",
    },
}

# Stages allowed to KEEP the changes they make (committed on the task branch).
# Every other stage is verify-only: any file change it leaves is discarded and
# flagged, so a run-capable Reviewer/Ops (or their marketing counterparts) can
# execute tests but cannot mutate the work it is judging.
WRITING_STAGES: dict[str, frozenset[str]] = {
    "code": frozenset({"build"}),
    "marketing": frozenset({"build"}),
}


def is_writing_stage(stage: str, track: str = "code") -> bool:
    return stage in WRITING_STAGES.get(track, frozenset())

# Linear stage order. Advancing past the last stage means the task is done.
STAGE_ORDER: tuple[str, ...] = STAGES  # ("spec", "build", "review", "deploy")


def role_for_stage(stage: str, track: str = "code") -> str:
    try:
        return STAGE_ROLE[track][stage]
    except KeyError as exc:
        raise KeyError(f"no role mapped for stage {stage!r} on track {track!r}") from exc


def permission_for_stage(stage: str, track: str = "code") -> str:
    try:
        return STAGE_PERMISSION[track][stage]
    except KeyError as exc:
        raise KeyError(f"no permission mode mapped for stage {stage!r} on track {track!r}") from exc


def next_stage(stage: str) -> str | None:
    """The stage after `stage`, or None if `stage` is the last (→ done)."""
    idx = STAGE_ORDER.index(stage)
    if idx + 1 < len(STAGE_ORDER):
        return STAGE_ORDER[idx + 1]
    return None


def select_next(tasks: list[Task]) -> Task | None:
    """The next task a tick should run.

    Actionable = status in {todo, in-progress}. blocked / awaiting-approval /
    done are skipped. Ties broken by board order (file-sorted), which the caller
    provides, so selection is deterministic.
    """
    for t in tasks:
        if t.is_actionable:
            return t
    return None


# --------------------------------------------------------------------------
# Approval gate
# --------------------------------------------------------------------------
def gate_reason(task: Task) -> str | None:
    """Why running this task's CURRENT stage needs board approval, or None.

    The gate fires for consequential work: the `deploy` stage (outward-facing /
    irreversible by nature) and any task flagged `needs_approval`. It does NOT
    fire if the task has already been approved (`approved_at` set).
    """
    if task.approved:
        return None
    if task.stage == "deploy":
        return "deploy stage is outward-facing / irreversible — board approval required"
    if task.needs_approval:
        return "task is flagged needs_approval — board approval required before this stage"
    return None


def should_gate(task: Task) -> bool:
    return gate_reason(task) is not None


# --------------------------------------------------------------------------
# Autonomy freeze (default ON) — the arm-gate
# --------------------------------------------------------------------------
# A *live* tick spawns a `bypassPermissions` claude that runs as the operator and
# sits OUTSIDE Oryn's kill-switch. The per-stage approval gate stops consequential
# work, but a live tick still spends budget and runs commands unattended the moment
# a systemd timer fires. So live execution is frozen by default and must be
# explicitly ARMED — a second, independent safety from the approval gate. Dry-run
# is always allowed (it mutates nothing). Arming is a deliberate operator act:
#   CURIA_ARMED=1        (env, per-invocation) OR
#   touch .curia/ARMED   (`foreman arm`, persistent until `foreman disarm`)

_TRUTHY = {"1", "true", "yes", "on"}


def is_armed(env, arm_file) -> bool:
    """True iff live autonomy is explicitly armed. Default (neither set) = frozen."""
    val = (env.get("CURIA_ARMED", "") or "").strip().lower()
    if val in _TRUTHY:
        return True
    try:
        return arm_file.exists()
    except OSError:
        return False


# --------------------------------------------------------------------------
# Governance guard (ADR-046 §4 / A2) — the governed thing may not auto-modify
# its own governor. A task whose diff touches any of these is NOT mechanically
# merged; a human reviews + merges by hand. Deliberately broad — over-flagging
# governance is safe, under-flagging is the F2 hole.
# --------------------------------------------------------------------------
GOVERNANCE_GLOBS: tuple[str, ...] = (
    "tools/foreman/foreman/*.py",        # Foreman's own gates (this file included)
    "tools/foreman/bin/*",               # the tick cron / arm path
    "hermes/action_surface*.py",         # the Oryn COMMIT gate
    "hermes/action_confirm*.py",         # the A1 confirm-token verify crypto
    "hermes/action_bridge*.py",          # the portal→sidecar confirm transport
    "portal/app/src/lib/server/confirm_token*",  # the A1 confirm-token signer
    "portal/app/src/routes/api/action/*",# the portal mint authority (A1 mint side)
    "hermes/mcp_proxy_sidecar.py",       # the AUTONOMY_FREEZE kill-switch + action gate
    ".claude/agents/*.md",               # role definitions = the org's authority
    "auth/*",                            # token crypto / cookies
    "curia/router.py",                   # the tenancy / session boundary
    "portal/app/src/hooks.server.ts",    # portal self-auth (ADR-045)
    "docs/*/adrs/ADR-006*",              # progressive autonomy
    "docs/*/adrs/ADR-033*",              # action surface + kill-switch
    "docs/*/adrs/ADR-046*",              # this ADR — the loop's own invariants
    "docs/security/foreman-fencing.md",  # the sandbox contract
)


def governance_touched(files) -> list[str]:
    """The subset of `files` that are governance-layer files (GOVERNANCE_GLOBS).
    Non-empty → a human must review + merge; Foreman must not auto-merge."""
    return [f for f in files if any(fnmatch.fnmatch(f, g) for g in GOVERNANCE_GLOBS)]


# --------------------------------------------------------------------------
# Budget accounting
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    reason: str


def budget_check(
    spent_today: float,
    per_tick_cap: float,
    per_day_cap: float,
    tick_estimate: float = 0.0,
) -> BudgetDecision:
    """Decide whether a live run may proceed under the caps.

    - A single tick may not be projected to exceed `per_tick_cap`.
    - The day's spend so far plus this tick's estimate may not exceed
      `per_day_cap`.
    A dry-run (estimate 0.0) is always allowed — it spends nothing.
    """
    if tick_estimate < 0 or spent_today < 0:
        return BudgetDecision(False, "negative spend is nonsensical — refusing")
    if tick_estimate == 0.0:
        return BudgetDecision(True, "dry-run spends nothing")
    if tick_estimate > per_tick_cap:
        return BudgetDecision(
            False,
            f"tick estimate ${tick_estimate:.2f} exceeds per-tick cap ${per_tick_cap:.2f}",
        )
    if spent_today + tick_estimate > per_day_cap:
        return BudgetDecision(
            False,
            f"would spend ${spent_today + tick_estimate:.2f} today, over daily cap ${per_day_cap:.2f}",
        )
    return BudgetDecision(True, "within budget")
