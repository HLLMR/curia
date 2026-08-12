"""The runner — assemble and (optionally) execute `claude -p` for a task's stage.

The prompt/argv builders are pure and testable. Live execution, the git worktree,
and the spend ledger are the only I/O here, and Foreman DEFAULTS TO DRY-RUN: a
tick prints the exact command it would run and changes nothing unless `--live`.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .board import Task
from .config import Config
from .pipeline import role_for_stage


def strip_frontmatter(text: str) -> str:
    """Return the body of a markdown file, dropping a leading --- ... --- block."""
    s = text.lstrip("\n")
    if not s.startswith("---"):
        return text.strip()
    rest = s[3:]
    idx = rest.find("\n---")
    if idx == -1:
        return text.strip()
    after = rest[idx + 4:]
    return after.lstrip("\n").rstrip()


def read_role_body(cfg: Config, role: str) -> str:
    path = cfg.agents_dir / f"{role}.md"
    if not path.exists():
        raise FileNotFoundError(f"no agent file for role {role!r} at {path}")
    return strip_frontmatter(path.read_text())


def read_soul(cfg: Config) -> str:
    if cfg.soul_path.exists():
        return strip_frontmatter(cfg.soul_path.read_text())
    return ""


def build_system_prompt(soul: str, role_body: str) -> str:
    """The appended system prompt: shared operating soul, then the role."""
    parts = [p for p in (soul.strip(), role_body.strip()) if p]
    return "\n\n---\n\n".join(parts)


DEPLOY_VERDICT_SAFE = "DEPLOY-VERDICT: SAFE"
DEPLOY_VERDICT_UNSAFE = "DEPLOY-VERDICT: UNSAFE"

# The review stage's verdict is ENFORCED (ADR-046 F4b): Foreman advances
# review→deploy only when the reviewer returns CONFIRMED. A REFUTED/UNVERIFIED/
# missing verdict blocks the task — the reviewer's judgment is a gate, not prose.
REVIEW_VERDICT_CONFIRMED = "REVIEW-VERDICT: CONFIRMED"
REVIEW_VERDICT_REFUTED = "REVIEW-VERDICT: REFUTED"
REVIEW_VERDICT_UNVERIFIED = "REVIEW-VERDICT: UNVERIFIED"

# The spec stage's buildability gate (the WBS gate): the architect declares
# whether the work fits ONE build pass. SPLIT blocks the parent BEFORE it reaches
# build — large jobs get chunked at planning, not discovered at build-timeout.
SPEC_VERDICT_BUILDABLE = "SPEC-VERDICT: BUILDABLE"
SPEC_VERDICT_SPLIT = "SPEC-VERDICT: SPLIT"


def build_user_prompt(task: Task, stage: str) -> str:
    """The per-turn instruction handed to the role for this stage."""
    role = role_for_stage(stage, task.track)
    base = (
        f"You are running the **{stage}** stage of Foreman task {task.id} as the "
        f"{role}.\n\n"
        "Run your checkpoint first: ground yourself in this repo's decision record "
        "(DECISIONS.md, docs/, ADRs, git history) and in the existing code before "
        "you act — what already governs this, what already exists, what it breaks.\n\n"
        f"## Task: {task.title}\n\n"
        f"{task.body.strip()}\n\n"
    )
    if stage == "spec":
        # The buildability gate (WBS): the architect MUST size the build and
        # decide whether it fits ONE Builder pass — one coherent, revertable commit,
        # buildable AND verifiable in a single run. If not, it splits. A large job
        # is chunked at PLANNING, never discovered at build-timeout.
        return base + (
            "This is the **spec** stage. Produce the spec as your final response "
            "(captured verbatim + handed to the Builder). Before you finish, run the "
            "**buildability gate**: could ONE Builder implement this in a single "
            "pass and hand the Reviewer one coherent, revertable commit? A job is "
            "TOO BIG if it spans more than one language/runtime or container, touches "
            "more than a handful of files of real logic, or could not be built AND "
            "verified in one focused pass.\n\n"
            f"If it fits: end with EXACTLY `{SPEC_VERDICT_BUILDABLE}`.\n"
            "If it is too big: **do NOT emit a monolith.** Decompose it (WBS) into "
            "the SMALLEST ordered, independently buildable / verifiable / revertable "
            "sub-tasks — name them `<PDR>a`, `<PDR>b`, … in required execution order, "
            "each with its own objective, acceptance criteria, and dependency — then "
            f"end with EXACTLY `{SPEC_VERDICT_SPLIT}` followed by the ordered list of "
            "sub-task slugs. Foreman blocks the parent on SPLIT so the chunks get "
            "created and built one at a time (small commits, easy rollback)."
        )
    if stage == "review":
        # The reviewer's verdict is a GATE (ADR-046 F4b), not prose — Foreman
        # advances only on CONFIRMED. Fail closed: default to REFUTED/UNVERIFIED
        # when the acceptance criteria cannot be empirically confirmed.
        return base + (
            "This is the **review** stage. Verify the change on this task's branch "
            "against the spec's acceptance criteria, empirically, on the running "
            "system. You may run tests/commands; you may NOT merge, push, apply, or "
            "edit anything — any edit you leave is discarded and flagged.\n\n"
            "Fail CLOSED: if you cannot empirically confirm a criterion, it is not "
            "confirmed. Watch specifically for work that reports success without "
            "being real, and for side effects the spec did not name.\n\n"
            f"End your response with EXACTLY one line: `{REVIEW_VERDICT_CONFIRMED}` "
            "only if every acceptance criterion is empirically met; "
            f"`{REVIEW_VERDICT_REFUTED}` if any is violated; or "
            f"`{REVIEW_VERDICT_UNVERIFIED}` if you could not verify. Foreman "
            "advances only on CONFIRMED; REFUTED/UNVERIFIED blocks the task."
        )
    if stage == "deploy":
        # The change is reviewed + board-approved and committed on this task's
        # branch. Your ONLY job is a final empirical safety check before Foreman
        # merges it to main. You may run tests/commands; you may NOT merge, push,
        # apply, or edit anything — Foreman does the merge based on your verdict.
        return base + (
            "This is the **deploy** stage. The change is already reviewed, "
            "board-approved, and committed on this task's branch. Do the final "
            "empirical safety check: run whatever tests/commands confirm the change "
            "is safe to merge to main (it is checked out in your worktree). "
            "**Do NOT merge, push, apply, or edit anything** — Foreman performs the "
            "merge mechanically based on your verdict, and any edit you leave is "
            "discarded.\n\n"
            f"End your response with EXACTLY one line: `{DEPLOY_VERDICT_SAFE}` if it "
            f"is safe to merge, or `{DEPLOY_VERDICT_UNSAFE}` (with the reason above "
            "it) if it is not. Foreman merges only on SAFE."
        )
    return base + (
        "Produce your stage output in the shape your role defines. **Emit your full "
        "stage output as your final response text** — it is captured verbatim into "
        "the task body and handed to the next stage. Do NOT write it to a separate "
        "file or a plan; your response IS the deliverable. If this work is "
        "consequential, irreversible, or outward-facing, STOP and say so — the board "
        "gates it; do not perform it."
    )


def worktree_path(cfg: Config, task: Task) -> Path:
    return cfg.worktree_base / task.id


def worktree_branch(task: Task) -> str:
    return f"foreman/{task.id.lower()}"


def build_claude_argv(
    cfg: Config,
    system_prompt: str,
    user_prompt: str,
    permission_mode: str,
) -> list[str]:
    """The exact argv for `claude -p`, JSON output.

    `permission_mode` is per-stage (see pipeline.permission_for_stage): read-only
    stages use `default`, the build stage uses `bypassPermissions` inside its
    isolated worktree. `plan` is never used — it orphans output to a plan file.

    MCP is **optional**. Curia grew up wired to a `dev-brain` MCP server that ran
    on the platform host; that host is gone. A repo that supplies its own
    `.mcp.json` gets it passed through, and a repo that doesn't runs without it.
    Passing `--mcp-config` for a file that does not exist makes every stage fail
    at launch, so the flag is only added when the file is actually there.
    """
    argv = [
        "claude",
        "-p",
        user_prompt,
        "--append-system-prompt",
        system_prompt,
    ]
    if cfg.mcp_config.exists():
        argv += ["--mcp-config", str(cfg.mcp_config)]
    argv += [
        "--permission-mode",
        permission_mode,
        "--output-format",
        "json",
    ]
    return argv


def describe(cfg: Config, task: Task, argv: list[str], cwd: Path, permission_mode: str) -> str:
    """Human-readable dry-run description of what a tick would do."""
    role = role_for_stage(task.stage, task.track)
    shown = " ".join(_shellish(a) for a in argv)
    return (
        f"DRY-RUN — task {task.id} · stage={task.stage} · role={role}\n"
        f"  cwd (worktree): {cwd}\n"
        f"  branch:         {worktree_branch(task)}\n"
        f"  permission:     {permission_mode}\n"
        f"  mcp:            {cfg.mcp_config if cfg.mcp_config.exists() else 'none (no .mcp.json)'}\n"
        f"  command:\n    {shown}\n"
        "  effect if --live: run the role, capture its output, append it to the "
        "task body, advance the stage (or gate if consequential)."
    )


def _shellish(arg: str) -> str:
    """Compact, single-line rendering of an argv element for the dry-run view."""
    one_line = arg.replace("\n", "\\n")
    if len(one_line) > 220:
        one_line = one_line[:217] + "..."
    if any(c in one_line for c in " \t\"'") or one_line == "":
        return "'" + one_line.replace("'", "'\\''") + "'"
    return one_line


# --------------------------------------------------------------------------
# Live execution + worktree (I/O)
# --------------------------------------------------------------------------
@dataclass
class RunResult:
    ok: bool
    text: str
    cost_usd: float
    raw: str


def ensure_worktree(cfg: Config, task: Task) -> Path:
    """Create (idempotently) a git worktree on a per-task branch for isolation.

    New branches are based on `cfg.base_branch` (main), so a task branch is
    always main + its own delta — never a stale HEAD. Task ids are monotonic
    (board.next_id), so a branch that already exists belongs to THIS task (an
    earlier stage) and is correctly reused across stages.
    """
    path = worktree_path(cfg, task)
    branch = worktree_branch(task)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path
    existing = subprocess.run(
        ["git", "-C", str(cfg.repo_root), "rev-parse", "--verify", branch],
        capture_output=True,
        text=True,
    )
    args = ["git", "-C", str(cfg.repo_root), "worktree", "add"]
    if existing.returncode == 0:
        args += [str(path), branch]
    else:
        args += ["-b", branch, str(path), cfg.base_branch]
    subprocess.run(args, check=True, capture_output=True, text=True)
    return path


def commit_worktree(cfg: Config, task: Task, stage: str) -> str | None:
    """Commit whatever the stage changed in the task's worktree, on the task
    branch, so the work is preserved instead of stranded as a loose diff.

    Returns the short commit sha, or None if the stage produced no changes
    (spec/review/deploy are read-only and normally leave the tree clean).
    """
    wt = worktree_path(cfg, task)
    status = subprocess.run(
        ["git", "-C", str(wt), "status", "--porcelain"],
        capture_output=True, text=True,
    )
    if not status.stdout.strip():
        return None
    subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True, capture_output=True, text=True)
    msg = f"foreman({task.id}): {stage} stage — {task.title}"
    subprocess.run(["git", "-C", str(wt), "commit", "-m", msg], check=True, capture_output=True, text=True)
    sha = subprocess.run(
        ["git", "-C", str(wt), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True,
    )
    return sha.stdout.strip()


def discard_worktree_changes(cfg: Config, task: Task) -> bool:
    """Throw away any uncommitted changes in the task's worktree.

    Verify-only enforcement: a run-capable but non-writing stage (Reviewer, Ops)
    may execute tests, but must not mutate the work it is judging. Returns True
    if anything was discarded (→ the caller flags it on the task).
    """
    wt = worktree_path(cfg, task)
    status = subprocess.run(
        ["git", "-C", str(wt), "status", "--porcelain"], capture_output=True, text=True
    )
    if not status.stdout.strip():
        return False
    subprocess.run(["git", "-C", str(wt), "checkout", "--", "."], capture_output=True, text=True)
    subprocess.run(["git", "-C", str(wt), "clean", "-fd"], capture_output=True, text=True)
    return True


@dataclass
class MergeResult:
    ok: bool
    detail: str


def changed_files(cfg: Config, task: Task) -> list[str]:
    """Files changed on the task branch vs the integration base (`base...branch`
    = the branch's own delta from the merge-base). Used by the governance guard
    (ADR-046 F2/A2) and the approval surface (F3)."""
    branch = worktree_branch(task)
    r = subprocess.run(
        ["git", "-C", str(cfg.repo_root), "diff", "--name-only",
         f"{cfg.base_branch}...{branch}"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


def diff_stat(cfg: Config, task: Task) -> str:
    """`git diff --stat base...branch` — surfaced at the approval gate so the
    human authority is not approving blind (ADR-046 F3)."""
    branch = worktree_branch(task)
    r = subprocess.run(
        ["git", "-C", str(cfg.repo_root), "diff", "--stat",
         f"{cfg.base_branch}...{branch}"],
        capture_output=True, text=True,
    )
    return r.stdout.strip() if r.returncode == 0 else "(diff unavailable)"


def merge_to_base(cfg: Config, task: Task) -> MergeResult:
    """Merge the task branch into the integration branch (main) and push.

    Runs in the main repo checkout. Only ever called at the deploy stage AFTER
    board approval. `--no-ff` keeps a merge record. On any git failure returns
    ok=False with the git error so the founder can finish by hand.
    """
    repo = str(cfg.repo_root)
    branch = worktree_branch(task)
    base = cfg.base_branch
    steps = [
        ["git", "-C", repo, "checkout", base],
        ["git", "-C", repo, "merge", "--no-ff", "-m",
         f"deploy({task.id}): {task.title}", branch],
        ["git", "-C", repo, "push", "origin", base],
    ]
    for step in steps:
        r = subprocess.run(step, capture_output=True, text=True)
        if r.returncode != 0:
            return MergeResult(False, f"`git {' '.join(step[3:])}` failed: {(r.stderr or r.stdout).strip()[:300]}")
    return MergeResult(True, f"merged {branch} → {base} and pushed origin/{base}")


# Env keys never inherited by a spawned run. Foreman runs as `hllmr` (operator,
# root-equivalent, outside Oryn's kill-switch); a `bypassPermissions` claude it
# spawns can already read the disk, so this is not a full sandbox — it is the
# cheap, honest half: keep account-level secrets out of the child PROCESS ENV so
# a run can't exfiltrate them by simply echoing its environment. A real FS fence
# (the child cannot read /srv/curia/secrets at all) is staged separately; see
# docs/security/foreman-fencing.md.
_SECRET_ENV_SUBSTRINGS = (
    "SECRET", "TOKEN", "PASSWORD", "API_KEY", "APIKEY", "HMAC",
    "OPENROUTER", "COHERE", "RESEND", "POSTGRES", "PG_PASSWORD",
    "PRIVATE_KEY", "CREDENTIAL",
)


def sanitized_env(base: dict | None = None) -> dict:
    """os.environ minus anything secret-shaped — the env a spawned run inherits."""
    import os
    src = os.environ if base is None else base
    return {k: v for k, v in src.items()
            if not any(s in k.upper() for s in _SECRET_ENV_SUBSTRINGS)}


def execute(argv: list[str], cwd: Path, timeout: int = 900) -> RunResult:
    """Run claude -p, parse the JSON result, extract text + cost.

    A stage that exceeds `timeout` is a FAILURE, not a crash: catch
    TimeoutExpired and return a failed RunResult so cmd_tick blocks the task
    cleanly (records nothing, leaves the branch untouched) instead of letting the
    exception propagate and kill Foreman with a traceback. A timeout almost always
    means the stage is too large for one pass — the fix is to split it (the
    architect's SPEC-VERDICT: SPLIT gate), not to grind a bigger monolith.
    """
    try:
        proc = subprocess.run(
            argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
            env=sanitized_env(),
        )
    except subprocess.TimeoutExpired:
        return RunResult(
            False,
            f"claude -p TIMED OUT after {timeout}s — the stage is too large for one "
            f"pass. Split it into ordered sub-tasks (the architect's SPEC-VERDICT: "
            f"SPLIT gate); do not just raise the timeout on a monolith.",
            0.0,
            "",
        )
    raw = proc.stdout
    if proc.returncode != 0:
        return RunResult(False, proc.stderr.strip() or "claude -p failed", 0.0, raw)
    return _parse_result(raw)


def _parse_result(raw: str) -> RunResult:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # Non-JSON output — treat the whole thing as the result text, no cost known.
        return RunResult(True, raw.strip(), 0.0, raw)
    text = data.get("result") or data.get("text") or ""
    cost = float(data.get("total_cost_usd") or data.get("cost_usd") or 0.0)
    is_error = bool(data.get("is_error", False))
    return RunResult(not is_error, str(text).strip(), cost, raw)
