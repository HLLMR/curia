"""Foreman CLI — tick / status / new / approve / block / unblock.

Thin orchestration over board.py, pipeline.py, and runner.py. `tick` defaults
to DRY-RUN: it prints the exact `claude -p` it would run and mutates nothing.
`--live` is the opt-in that actually invokes Claude Code, enforces the budget
cap, isolates the run in a git worktree, and advances the task.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import sys

from . import ledger, runner
from .board import Board, Task, TRACKS
from .config import Config
from .distill import auto_distill_outcome
from .pipeline import budget_check, gate_reason, governance_touched, is_armed, is_writing_stage, permission_for_stage, role_for_stage, select_next
from .pipeline_advance import advance_after_success


def _arm_file(cfg: Config):
    return cfg.state_dir / "ARMED"


def _now_date() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


def _now_stamp() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------
def cmd_status(cfg: Config, args) -> int:
    board = Board.load(cfg.board_dir)
    if not board.tasks:
        print("board is empty — `foreman new \"Title\"` to add a task.")
        return 0

    order = {"spec": 0, "build": 1, "review": 2, "deploy": 3}
    tasks = sorted(board.tasks, key=lambda t: (order.get(t.stage, 9), t.id))

    id_w = max(len("ID"), *(len(t.id) for t in tasks))
    print(f"  {'ID':<{id_w}}  {'STAGE':<7}  {'STATUS':<17}  {'ROLE':<9}  APPR  TITLE")
    print(f"  {'-' * id_w}  {'-' * 7}  {'-' * 17}  {'-' * 9}  ----  -----")
    for t in tasks:
        appr = "gate" if t.needs_approval else " -  "
        if t.approved:
            appr = " ok "
        print(
            f"  {t.id:<{id_w}}  {t.stage:<7}  {t.status:<17}  {t.role:<9}  {appr}  {t.title}"
        )

    pending = [t for t in tasks if t.status == "awaiting-approval"]
    if pending:
        print("\nPending approvals (run `foreman approve <id>`):")
        for t in pending:
            print(f"  - {t.id} @ {t.stage} — {t.title}")

    nxt = select_next(tasks)
    print(
        f"\nNext tick would run: {nxt.id} ({nxt.stage}/{role_for_stage(nxt.stage, nxt.track)})"
        if nxt
        else "\nNext tick: nothing actionable."
    )
    spent = ledger.spent_today(cfg.ledger_path)
    print(
        f"Spend today: ${spent:.4f} / ${cfg.budget_per_day_usd:.2f} day cap "
        f"(${cfg.budget_per_tick_usd:.2f} per tick)."
    )
    return 0


# --------------------------------------------------------------------------
# new
# --------------------------------------------------------------------------
def cmd_new(cfg: Config, args) -> int:
    if args.track not in TRACKS:
        print(f"invalid --track {args.track!r}; must be one of {', '.join(TRACKS)}", file=sys.stderr)
        return 1
    board = Board.load(cfg.board_dir)
    role = args.role or role_for_stage("spec", args.track)
    task = Task(
        id=board.next_id(),
        title=args.title,
        status="todo",
        stage="spec",
        role=role,
        track=args.track,
        needs_approval=bool(args.needs_approval),
        created=_now_date(),
        approved_at=None,
        body=f"# Ask\n\n{args.body or args.title}\n",
    )
    path = board.save(task)
    print(f"created {task.id} at {path}")
    return 0


# --------------------------------------------------------------------------
# approve / block / unblock
# --------------------------------------------------------------------------
def _mutate(cfg: Config, task_id: str):
    board = Board.load(cfg.board_dir)
    task = board.get(task_id)
    if task is None:
        print(f"no such task: {task_id}", file=sys.stderr)
        return board, None
    return board, task


def _last_review_verdict(task) -> str:
    """The last REVIEW-VERDICT line recorded in the task body, or a marker."""
    for line in reversed(task.body.splitlines()):
        if "REVIEW-VERDICT:" in line:
            return line.strip()
    return "(no review verdict recorded)"


def cmd_approve(cfg: Config, args) -> int:
    board, task = _mutate(cfg, args.id)
    if task is None:
        return 1
    # Do not sign blind (ADR-046 F3): surface the diff, the review verdict, and
    # whether this touches the governance layer BEFORE recording approval.
    gov = governance_touched(runner.changed_files(cfg, task))
    print(f"── approving {task.id} · stage={task.stage} · role={task.role} ──")
    print(runner.diff_stat(cfg, task) or "  (no diff on branch)")
    print(f"  review verdict: {_last_review_verdict(task)}")
    if gov:
        print(f"  ⚠ GOVERNANCE-TOUCHING: {', '.join(gov)}")
        print("     Foreman will REFUSE to auto-merge this — you merge by hand after review.")
    task.approved_at = _now_stamp()
    if task.status == "awaiting-approval":
        task.status = "in-progress"
    note = f"Approved by operator at {task.approved_at}. Released for next tick."
    if gov:
        note += f" GOVERNANCE-TOUCHING ({', '.join(gov)}) — manual merge required."
    task.append_output("board", "approval", note)
    board.save(task)
    print(f"approved {task.id} — released for next tick ({task.stage}/{task.role}).")
    return 0


def cmd_block(cfg: Config, args) -> int:
    board, task = _mutate(cfg, args.id)
    if task is None:
        return 1
    task.status = "blocked"
    task.append_output("board", "blocked", args.reason or "Parked by operator.")
    board.save(task)
    print(f"blocked {task.id}.")
    return 0


def cmd_arm(cfg: Config, args) -> int:
    f = _arm_file(cfg)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_now_stamp() + "\n", encoding="utf-8")
    print(f"ARMED — live ticks are now allowed (flag: {f}).\n"
          f"  Disarm with `foreman disarm`. Autonomy is a consequential state; "
          f"leave it off unless you are actively supervising.")
    return 0


def cmd_disarm(cfg: Config, args) -> int:
    f = _arm_file(cfg)
    existed = f.exists()
    if existed:
        f.unlink()
    print("DISARMED — live ticks are frozen again."
          if existed else "already disarmed — live ticks are frozen.")
    return 0


def cmd_unblock(cfg: Config, args) -> int:
    board, task = _mutate(cfg, args.id)
    if task is None:
        return 1
    task.status = "in-progress" if task.stage != "spec" else "todo"
    task.append_output("board", "unblocked", "Un-parked by operator.")
    board.save(task)
    print(f"unblocked {task.id} — status {task.status}.")
    return 0


# --------------------------------------------------------------------------
# tick
# --------------------------------------------------------------------------
def cmd_tick(cfg: Config, args) -> int:
    board = Board.load(cfg.board_dir)
    task = select_next(board.tasks)
    if task is None:
        print("no actionable tasks (todo / in-progress). Nothing to do.")
        return 0

    stage = task.stage
    role = role_for_stage(stage, task.track)

    # 1) Approval gate — consequential work stops here for the board.
    reason = gate_reason(task)
    if reason:
        if args.live:
            task.status = "awaiting-approval"
            task.append_output(
                "foreman", "gate",
                f"GATE at stage `{stage}` ({role}): {reason}\n\n"
                "Run `foreman approve " + task.id + "` to release.",
            )
            board.save(task)
            print(f"GATE — {task.id} set to awaiting-approval: {reason}")
        else:
            print(
                f"DRY-RUN — task {task.id} · stage={stage} · role={role}\n"
                f"  would GATE (awaiting-approval): {reason}\n"
                f"  release with: foreman approve {task.id}"
            )
        return 0

    # 2) Assemble the exact claude -p invocation.
    soul = runner.read_soul(cfg)
    role_body = runner.read_role_body(cfg, role)
    system_prompt = runner.build_system_prompt(soul, role_body)
    user_prompt = runner.build_user_prompt(task, stage)
    permission_mode = permission_for_stage(stage, task.track)
    argv = runner.build_claude_argv(cfg, system_prompt, user_prompt, permission_mode)
    cwd = runner.worktree_path(cfg, task)

    # 3) DRY-RUN default — print and stop, mutate nothing.
    if not args.live:
        print(runner.describe(cfg, task, argv, cwd, permission_mode))
        return 0

    # 4) LIVE — autonomy freeze (default ON), then budget gate, isolate, run.
    # A live tick runs the operator's shell unattended and is OUTSIDE Oryn's
    # kill-switch, so it is frozen unless explicitly armed (independent of the
    # approval gate). A scheduled timer that fires while disarmed does nothing.
    if not is_armed(os.environ, _arm_file(cfg)):
        print(
            f"FROZEN — {task.id}: live autonomy is not armed; refusing to spawn a "
            f"live run.\n  Arm deliberately with `foreman arm` (or CURIA_ARMED=1 "
            f"for one invocation), then re-tick.\n  Dry-run (no --live) is always "
            f"allowed and mutates nothing."
        )
        return 3

    spent = ledger.spent_today(cfg.ledger_path)
    decision = budget_check(
        spent, cfg.budget_per_tick_usd, cfg.budget_per_day_usd,
        tick_estimate=cfg.budget_per_tick_usd,  # conservative worst-case for one tick
    )
    if not decision.allowed:
        print(f"BUDGET — refusing live tick for {task.id}: {decision.reason}")
        return 2

    worktree = runner.ensure_worktree(cfg, task)
    print(f"LIVE — running {task.id} stage={stage} role={role} in {worktree} ...")
    result = runner.execute(argv, worktree, timeout=cfg.exec_timeout_s)
    new_total = ledger.record(cfg.ledger_path, result.cost_usd)
    print(f"  cost ${result.cost_usd:.4f} (today ${new_total:.4f})")

    if not result.ok:
        task.status = "blocked"
        task.append_output(role, f"{stage} (FAILED)", result.text or "claude -p reported an error.")
        board.save(task)
        print(f"BLOCKED — {task.id}: run failed; see task body. Left status=blocked.")
        return 2

    # Writing stages KEEP their change (committed on the task branch); every
    # other stage is verify-only — discard and flag anything it left behind, so
    # a run-capable Reviewer/Ops can execute tests but can't mutate the work.
    if is_writing_stage(stage, task.track):
        committed = runner.commit_worktree(cfg, task, stage)
        if committed:
            print(f"  committed on {runner.worktree_branch(task)} @ {committed}")
    else:
        if runner.discard_worktree_changes(cfg, task):
            note = f"{role} left edits in the worktree — DISCARDED ({stage} is verify-only)."
            print(f"  ⚠ {note}")
            task.append_output("foreman", f"{stage} guard", note)

    task.append_output(role, stage, result.text)

    # Spec buildability gate (the WBS gate): a SPLIT verdict blocks the parent
    # BEFORE build — a too-large job is chunked at planning, not discovered at
    # build-timeout. The decomposition (sub-task slugs) is in the task body.
    if stage == "spec" and runner.SPEC_VERDICT_SPLIT in result.text:
        task.status = "blocked"
        task.append_output(
            "foreman", "spec",
            "Architect returned SPEC-VERDICT: SPLIT — too large for one build. NOT "
            "advancing; parent blocked. Create the ordered sub-tasks (PDR Xa/Xb/…) "
            "from the decomposition above and build them one at a time.",
        )
        board.save(task)
        print(f"SPLIT — {task.id}: too large for one build; blocked. Create the "
              f"ordered sub-tasks from the WBS in the task body.")
        return 0

    # Review verdict is a GATE (ADR-046 F4b): advance only on CONFIRMED. A
    # REFUTED/UNVERIFIED/missing verdict blocks — the reviewer's judgment is
    # enforced, not merely captured as prose.
    if stage == "review" and runner.REVIEW_VERDICT_CONFIRMED not in result.text:
        task.status = "blocked"
        task.append_output(
            "foreman", "review",
            "Reviewer did NOT return REVIEW-VERDICT: CONFIRMED — NOT advancing to "
            "deploy; task blocked. Address the finding and re-review.",
        )
        board.save(task)
        print(f"BLOCKED — {task.id}: review not CONFIRMED; see task body.")
        return 2

    # Deploy: the ops verify just ran. Merge to main only on an explicit SAFE
    # verdict — otherwise block (the change stays on its branch for a human).
    if stage == "deploy":
        if runner.DEPLOY_VERDICT_SAFE not in result.text:
            task.status = "blocked"
            task.append_output("foreman", "deploy", "Ops did not return DEPLOY-VERDICT: SAFE — NOT merging; left on branch.")
            board.save(task)
            print(f"BLOCKED — {task.id}: no SAFE verdict; not merged. See task body.")
            return 2
        # Governance guard (ADR-046 A2): the governed thing may not auto-modify its
        # governor. A diff touching the governance layer is NEVER mechanically
        # merged — a human reviews + merges by hand.
        gov = governance_touched(runner.changed_files(cfg, task))
        if gov:
            task.status = "blocked"
            task.append_output(
                "foreman", "deploy",
                "GOVERNANCE-TOUCHING change (ADR-046 A2) — Foreman will NOT "
                "mechanically merge its own governor. A human must review + merge "
                "by hand. Touched: " + ", ".join(gov),
            )
            board.save(task)
            print(f"BLOCKED — {task.id}: governance-touching diff; merge by hand. "
                  f"Files: {', '.join(gov)}")
            return 2
        merge = runner.merge_to_base(cfg, task)
        task.append_output("foreman", "deploy", merge.detail)
        print(f"  deploy: {merge.detail}")
        if not merge.ok:
            task.status = "blocked"
            board.save(task)
            print(f"BLOCKED — {task.id}: merge failed; resolve + retry. Left status=blocked.")
            return 2

    advance_after_success(task)

    # Auto-distill the outcome into Oryn-0 once the task is done, so the next
    # session inherits it (PDR-000). Best-effort — a failed distill logs into
    # the task body but does NOT unwind advance / status; the code shipped.
    if task.status == "done":
        auto_distill_outcome(cfg, task)

    board.save(task)
    print(f"OK — {task.id} advanced to stage={task.stage} status={task.status}.")
    return 0


# --------------------------------------------------------------------------
# argparse
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="foreman", description="Thin local orchestrator for role-instructed Claude Code agents.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="render the board").set_defaults(func=cmd_status)

    t = sub.add_parser("tick", help="run the next actionable task's stage (DRY-RUN default)")
    t.add_argument("--live", action="store_true", help="actually invoke claude -p (opt-in)")
    t.set_defaults(func=cmd_tick)

    n = sub.add_parser("new", help="create a new todo task at the spec stage")
    n.add_argument("title")
    n.add_argument("--role", help="override the spec-stage role (default: foreman-architect)")
    n.add_argument("--track", default="code", help="code (default) / marketing")
    n.add_argument("--body", help="task body / the ask (default: the title)")
    n.add_argument("--needs-approval", action="store_true", dest="needs_approval",
                   help="gate every stage of this task for board approval")
    n.set_defaults(func=cmd_new)

    a = sub.add_parser("approve", help="release an awaiting-approval task")
    a.add_argument("id")
    a.set_defaults(func=cmd_approve)

    b = sub.add_parser("block", help="park a task")
    b.add_argument("id")
    b.add_argument("--reason")
    b.set_defaults(func=cmd_block)

    u = sub.add_parser("unblock", help="un-park a task")
    u.add_argument("id")
    u.set_defaults(func=cmd_unblock)

    sub.add_parser("arm", help="allow live ticks (autonomy freeze OFF)").set_defaults(func=cmd_arm)
    sub.add_parser("disarm", help="freeze live ticks (default)").set_defaults(func=cmd_disarm)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = Config.load()
    return args.func(cfg, args)
