"""Auto-distill pure logic — section extraction + markdown assembly + gates."""

from pathlib import Path

from curia import distill
from curia.board import Task
from curia.config import Config
from curia.distill import (
    GitSummary,
    auto_distill_outcome,
    build_outcome_markdown,
    extract_ask,
    extract_stage_output,
    should_run,
)
from curia.pipeline import role_for_stage


def _task(body: str) -> Task:
    return Task(
        id="TASK-0042",
        title="Small demo thing",
        status="done",
        stage="deploy",
        role=role_for_stage("deploy"),
        created="2026-07-28",
        body=body,
    )


def _cfg(tmp_path: Path) -> Config:
    return Config(
        repo_root=tmp_path,
        board_dir=tmp_path / "board",
        agents_dir=tmp_path / ".claude" / "agents",
        state_dir=tmp_path / ".curia",
        worktree_base=tmp_path / ".curia" / "worktrees",
        ledger_path=tmp_path / ".curia" / "ledger.json",
        mcp_config=tmp_path / ".mcp.json",
        soul_path=tmp_path / "SOUL.md",
        base_branch="main",
        budget_per_tick_usd=2.0,
        budget_per_day_usd=5.0,
        exec_timeout_s=900,
    )


BODY_SAMPLE = """# Ask

Do the small thing.

## foreman-architect — spec (2026-07-28 19:00 UTC)

The spec body. Multi-paragraph.

Second paragraph.

## builder — build (2026-07-28 19:10 UTC)

The build output.

## reviewer — review (2026-07-28 19:20 UTC)

CONFIRMED: it works.

## board — approval (2026-07-28 19:25 UTC)

Approved by operator at 2026-07-28 19:25 UTC. Released for next tick.

## ops — deploy (2026-07-28 19:30 UTC)

Ran the smoke check. No regressions.

DEPLOY-VERDICT: SAFE

## foreman — deploy (2026-07-28 19:31 UTC)

merged foreman/task-0042 → main and pushed origin/main
"""


# --- pure extraction -----------------------------------------------------
def test_extract_ask_returns_body_under_ask_heading():
    assert extract_ask(BODY_SAMPLE) == "Do the small thing."


def test_extract_ask_absent_returns_empty():
    assert extract_ask("## something else\n\nbody\n") == ""


def test_extract_stage_output_pulls_named_block():
    spec = extract_stage_output(BODY_SAMPLE, "foreman-architect", "spec")
    assert spec.startswith("The spec body. Multi-paragraph.")
    assert "Second paragraph." in spec
    # It stops at the next stage heading, so builder content leaks through NEVER.
    assert "The build output." not in spec


def test_extract_stage_output_deploy_keeps_verdict_line():
    deploy = extract_stage_output(BODY_SAMPLE, "ops", "deploy")
    assert "DEPLOY-VERDICT: SAFE" in deploy
    assert "Ran the smoke check." in deploy
    # Merge-log detail belongs to the *foreman* deploy block, not ops'.
    assert "merged foreman/task-0042" not in deploy


def test_extract_stage_output_missing_returns_empty():
    assert extract_stage_output(BODY_SAMPLE, "ops", "spec") == ""


# --- markdown assembly ---------------------------------------------------
def test_build_outcome_markdown_has_four_sections():
    summary = GitSummary(commits="abc1234 fix(x): thing", stat="1 file changed, 2 insertions(+)")
    out = build_outcome_markdown(_task(BODY_SAMPLE), summary)
    for heading in ("## Ask", "## Spec", "## What shipped", "## Deploy verdict"):
        assert heading in out, f"missing section {heading!r} in outcome doc"
    assert out.startswith("# Foreman TASK-0042 — Small demo thing")
    assert "Do the small thing." in out
    assert "The spec body." in out
    assert "DEPLOY-VERDICT: SAFE" in out
    assert "abc1234 fix(x): thing" in out
    assert "1 file changed" in out


def test_build_outcome_markdown_empty_sections_are_placeheld():
    # No stage outputs at all — the sections still appear, no silent skip.
    body = "# Ask\n\nBare ask, nothing shipped.\n"
    out = build_outcome_markdown(_task(body), GitSummary(commits="", stat=""))
    assert "## Spec\n\n(empty)" in out
    assert "## Deploy verdict\n\n(empty)" in out
    assert "(no git summary available)" in out


# --- gates ---------------------------------------------------------------
def test_should_run_defaults_on():
    assert should_run({}) is True
    assert should_run({"CURIA_AUTO_DISTILL": ""}) is True
    assert should_run({"CURIA_AUTO_DISTILL": "1"}) is True


def test_should_run_off_when_explicitly_falsy():
    for v in ("0", "false", "no", "off", "OFF"):
        assert should_run({"CURIA_AUTO_DISTILL": v}) is False, v


# --- orchestrator (I/O stubbed) -----------------------------------------
def test_auto_distill_outcome_skips_when_toggle_off(tmp_path):
    cfg = _cfg(tmp_path)
    t = _task(BODY_SAMPLE)
    auto_distill_outcome(cfg, t, env={"CURIA_AUTO_DISTILL": "0"})
    assert "CURIA_AUTO_DISTILL is off" in t.body
    # And it never touched the outcomes dir (no script call attempted).
    assert not (cfg.state_dir / "outcomes").exists()


def test_auto_distill_outcome_skips_when_hermes_down(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    t = _task(BODY_SAMPLE)
    monkeypatch.setattr(distill, "_hermes_running", lambda _c: False)
    auto_distill_outcome(cfg, t, env={})
    assert "not running" in t.body
    assert "distill manually" in t.body


def test_auto_distill_outcome_skips_when_script_missing(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    t = _task(BODY_SAMPLE)
    monkeypatch.setattr(distill, "_hermes_running", lambda _c: True)
    # cfg.repo_root=tmp_path has no scripts/distill_to_devbrain.sh.
    auto_distill_outcome(cfg, t, env={})
    assert "distill script not found" in t.body


def test_auto_distill_outcome_success_writes_artifact_and_appends_delta(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    (cfg.repo_root / "scripts").mkdir(parents=True)
    script = cfg.repo_root / "scripts" / "distill_to_devbrain.sh"
    script.write_text("#!/bin/sh\necho stub\n")
    script.chmod(0o755)
    t = _task(BODY_SAMPLE)

    monkeypatch.setattr(distill, "_hermes_running", lambda _c: True)
    monkeypatch.setattr(
        distill, "git_summary",
        lambda _r, _b, _br: GitSummary(commits="abc1234 do the thing", stat="1 file changed"),
    )
    monkeypatch.setattr(
        distill, "_run_distill_script",
        lambda *_args, **_kw: (0, "distill_to_devbrain: DONE — dev-brain 100 -> 103 nodes (+3)"),
    )

    auto_distill_outcome(cfg, t, env={})

    artifact = cfg.state_dir / "outcomes" / "TASK-0042.md"
    assert artifact.is_file()
    md = artifact.read_text()
    assert "## Ask" in md and "## Deploy verdict" in md
    assert "abc1234 do the thing" in md
    # The delta line (before -> after (+N)) makes it into the task body — the
    # ONLY thing that proves the distill actually landed nodes.
    assert "+3" in t.body
    assert "Distilled outcome into Oryn-0" in t.body


def test_auto_distill_outcome_failure_appends_failed_note_but_no_status_change(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    (cfg.repo_root / "scripts").mkdir(parents=True)
    script = cfg.repo_root / "scripts" / "distill_to_devbrain.sh"
    script.write_text("#!/bin/sh\nexit 1\n")
    script.chmod(0o755)
    t = _task(BODY_SAMPLE)
    original_status = t.status  # "done"

    monkeypatch.setattr(distill, "_hermes_running", lambda _c: True)
    monkeypatch.setattr(
        distill, "git_summary",
        lambda _r, _b, _br: GitSummary(commits="", stat=""),
    )
    monkeypatch.setattr(
        distill, "_run_distill_script",
        lambda *_args, **_kw: (2, "ERROR: Roz rejected the ingest: {\"error\": \"bad\"}"),
    )

    auto_distill_outcome(cfg, t, env={})

    assert "distill FAILED (exit 2)" in t.body
    assert "Roz rejected the ingest" in t.body
    # A failed distill is a logged omission, NOT a rollback.
    assert t.status == original_status
    # Artifact is preserved so the operator can re-run.
    assert (cfg.state_dir / "outcomes" / "TASK-0042.md").is_file()
