"""Pipeline pure logic — mapping, selection, gate, advance, budget."""

import pytest

from curia.board import BoardError, Task, TRACKS
from curia.pipeline import (
    STAGE_ROLE,
    budget_check,
    gate_reason,
    is_armed,
    is_writing_stage,
    next_stage,
    permission_for_stage,
    role_for_stage,
    select_next,
    should_gate,
)
from curia.pipeline_advance import advance_after_success


def mk(stage="spec", status="todo", needs_approval=False, approved_at=None, tid="TASK-0001", track="code"):
    return Task(
        id=tid,
        title="t",
        status=status,
        stage=stage,
        role=role_for_stage(stage, track),
        track=track,
        needs_approval=needs_approval,
        created="2026-07-27",
        approved_at=approved_at,
    )


# --- stage -> role, keyed by track ----------------------------------------
def test_stage_role_map_is_complete():
    assert STAGE_ROLE == {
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


def test_role_for_stage():
    assert role_for_stage("build") == "builder"
    assert role_for_stage("spec") == "foreman-architect"
    with pytest.raises(KeyError):
        role_for_stage("nope")


def test_role_for_stage_default_no_track_resolves_code():
    # No track argument at all -> "code" (unchanged call sites keep working).
    assert role_for_stage("build") == role_for_stage("build", "code")


def test_role_for_stage_marketing_track():
    assert role_for_stage("spec", "marketing") == "strategist"
    assert role_for_stage("build", "marketing") == "copywriter"
    assert role_for_stage("review", "marketing") == "editor"
    assert role_for_stage("deploy", "marketing") == "publisher"


def test_role_for_stage_invalid_track_raises_keyerror():
    with pytest.raises(KeyError):
        role_for_stage("spec", "gremlin")


def test_permission_for_stage():
    # spec reads; build/review/deploy run commands; plan is never used.
    assert permission_for_stage("spec") == "default"
    assert permission_for_stage("build") == "bypassPermissions"
    assert permission_for_stage("review") == "bypassPermissions"
    assert permission_for_stage("deploy") == "bypassPermissions"
    assert "plan" not in {permission_for_stage(s) for s in ("spec", "build", "review", "deploy")}
    with pytest.raises(KeyError):
        permission_for_stage("nope")


def test_permission_for_stage_default_no_track_resolves_code():
    assert permission_for_stage("build") == permission_for_stage("build", "code")


def test_permission_for_stage_marketing_track_same_shape():
    assert permission_for_stage("spec", "marketing") == "default"
    for stage in ("build", "review", "deploy"):
        assert permission_for_stage(stage, "marketing") == "bypassPermissions"


def test_only_build_keeps_its_changes():
    # Verify-only enforcement: build keeps its diff; review/deploy/spec do not,
    # so a run-capable Reviewer/Ops can execute but not mutate the work it judges.
    assert is_writing_stage("build") is True
    assert is_writing_stage("review") is False
    assert is_writing_stage("deploy") is False
    assert is_writing_stage("spec") is False


def test_is_writing_stage_marketing_track():
    assert is_writing_stage("build", "marketing") is True
    assert is_writing_stage("review", "marketing") is False
    assert is_writing_stage("deploy", "marketing") is False
    assert is_writing_stage("spec", "marketing") is False


# --- marketing track: gate + validation -----------------------------------
def test_marketing_publish_stage_always_gates():
    t = mk(stage="deploy", track="marketing", needs_approval=False)
    assert gate_reason(t) is not None


def test_invalid_track_rejected_by_validate():
    t = mk(stage="spec")
    t.track = "gremlin"
    with pytest.raises(BoardError):
        t.validate()


def test_tracks_covers_code_and_marketing():
    assert TRACKS == ("code", "marketing")


def test_next_stage_walks_then_ends():
    assert next_stage("spec") == "build"
    assert next_stage("build") == "review"
    assert next_stage("review") == "deploy"
    assert next_stage("deploy") is None


# --- next-task selection -------------------------------------------------
def test_select_skips_blocked_and_awaiting_and_done():
    tasks = [
        mk(status="blocked", tid="TASK-0001"),
        mk(status="awaiting-approval", tid="TASK-0002"),
        mk(status="done", tid="TASK-0003"),
        mk(status="todo", tid="TASK-0004"),
    ]
    picked = select_next(tasks)
    assert picked is not None and picked.id == "TASK-0004"


def test_select_returns_none_when_nothing_actionable():
    assert select_next([mk(status="done"), mk(status="blocked")]) is None


def test_select_prefers_board_order():
    tasks = [mk(status="in-progress", tid="TASK-0002"), mk(status="todo", tid="TASK-0005")]
    assert select_next(tasks).id == "TASK-0002"


# --- approval gate -------------------------------------------------------
def test_deploy_stage_always_gates():
    assert should_gate(mk(stage="deploy")) is True
    assert "deploy" in gate_reason(mk(stage="deploy"))


def test_needs_approval_gates_any_stage():
    assert should_gate(mk(stage="spec", needs_approval=True)) is True


def test_plain_spec_does_not_gate():
    assert should_gate(mk(stage="spec")) is False
    assert gate_reason(mk(stage="spec")) is None


def test_approved_task_does_not_gate_even_on_deploy():
    t = mk(stage="deploy", approved_at="2026-07-27 12:00 UTC")
    assert should_gate(t) is False


# --- advance -------------------------------------------------------------
def test_advance_moves_stage_and_role_and_clears_approval():
    t = mk(stage="review", status="in-progress", approved_at="x")
    advance_after_success(t)
    assert t.stage == "deploy"
    assert t.role == "ops"
    assert t.status == "in-progress"
    assert t.approved_at is None  # per-stage approval cleared


def test_advance_from_deploy_marks_done():
    t = mk(stage="deploy", status="in-progress", approved_at="x")
    advance_after_success(t)
    assert t.status == "done"
    assert t.approved_at is None


def test_advance_then_deploy_regates():
    # review approved -> advance to deploy -> deploy must gate again (fresh sign-off).
    t = mk(stage="review", status="in-progress", approved_at="approved-for-review")
    advance_after_success(t)
    assert should_gate(t) is True


# --- budget --------------------------------------------------------------
def test_budget_allows_within_caps():
    d = budget_check(spent_today=1.0, per_tick_cap=2.0, per_day_cap=5.0, tick_estimate=1.5)
    assert d.allowed is True


def test_budget_blocks_over_tick_cap():
    d = budget_check(spent_today=0.0, per_tick_cap=2.0, per_day_cap=5.0, tick_estimate=3.0)
    assert d.allowed is False
    assert "per-tick" in d.reason


def test_budget_blocks_over_day_cap():
    d = budget_check(spent_today=4.5, per_tick_cap=2.0, per_day_cap=5.0, tick_estimate=1.0)
    assert d.allowed is False
    assert "daily cap" in d.reason


def test_budget_dry_run_estimate_zero_always_ok():
    d = budget_check(spent_today=100.0, per_tick_cap=2.0, per_day_cap=5.0, tick_estimate=0.0)
    assert d.allowed is True


def test_budget_refuses_negative():
    assert budget_check(-1.0, 2.0, 5.0, 0.0).allowed is False


# --- autonomy freeze (arm-gate) ------------------------------------------
def test_default_is_frozen(tmp_path):
    # Neither env nor arm file → live autonomy is OFF.
    assert is_armed({}, tmp_path / "ARMED") is False


def test_env_arms(tmp_path):
    for v in ("1", "true", "YES", "on"):
        assert is_armed({"CURIA_ARMED": v}, tmp_path / "ARMED") is True
    assert is_armed({"CURIA_ARMED": "0"}, tmp_path / "ARMED") is False
    assert is_armed({"CURIA_ARMED": ""}, tmp_path / "ARMED") is False


def test_arm_file_arms(tmp_path):
    f = tmp_path / "ARMED"
    assert is_armed({}, f) is False
    f.write_text("armed\n")
    assert is_armed({}, f) is True


# --- governance guard (ADR-046 A2) ---------------------------------------
def test_governance_touched_flags_the_governor():
    from curia.pipeline import governance_touched
    files = [
        "tools/foreman/foreman/cli.py",              # Foreman's own gate
        "hermes/action_surface.py",                  # the Oryn COMMIT gate
        "hermes/mcp_proxy_sidecar.py",               # the kill-switch
        ".claude/agents/reviewer.md",                # a role definition
        "curia/router.py",                           # tenancy boundary
        "docs/backend/adrs/ADR-046-operator-loop.md",# the governance ADR
        "auth/tokens.py",                            # token crypto
        "hermes/prism.py",                           # NOT governance
        "portal/app/src/routes/x/+page.svelte",      # NOT governance
        "docs/THESIS.md",                            # NOT governance
    ]
    hit = set(governance_touched(files))
    assert {"tools/foreman/foreman/cli.py", "hermes/action_surface.py",
            "hermes/mcp_proxy_sidecar.py", ".claude/agents/reviewer.md",
            "curia/router.py", "docs/backend/adrs/ADR-046-operator-loop.md",
            "auth/tokens.py"} <= hit
    assert "hermes/prism.py" not in hit
    assert "portal/app/src/routes/x/+page.svelte" not in hit
    assert "docs/THESIS.md" not in hit


def test_governance_touched_empty_for_ordinary_diff():
    from curia.pipeline import governance_touched
    assert governance_touched(["hermes/prism.py", "docs/THESIS.md", "README.md"]) == []


def test_governance_touched_flags_marketing_role_and_pipeline():
    # The marketing track's role definitions and pipeline.py's own track
    # mapping are governance just like the code track's.
    from curia.pipeline import governance_touched
    files = [".claude/agents/strategist.md", "tools/foreman/foreman/pipeline.py"]
    hit = set(governance_touched(files))
    assert {".claude/agents/strategist.md", "tools/foreman/foreman/pipeline.py"} <= hit
