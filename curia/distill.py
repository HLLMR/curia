"""Foreman-outcome auto-distill — feed a completed task into Oryn-0.

The hook fires from `cli.cmd_tick` immediately after `advance_after_success`
promotes a task to `status=done`. It assembles a curated markdown (H2 sections
= clean nodes per PRISM's whole-doc chunker) with the ask, the spec, what
shipped, and the deploy verdict; runs `scripts/distill_to_devbrain.sh` on it;
and appends the resulting node-delta line to the task body so the operator
SEES it landed. All I/O is best-effort: a failed distill is a logged omission,
NOT a rollback trigger — the code shipped, the merge happened, and freezing
the pipeline on a broken dev-brain would be its own footgun.

Pure functions (section extractors, markdown assembly, `should_run`) sit above
the one I/O orchestrator so the shape is directly testable without touching
docker or the dev-brain.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .board import Task
from .config import Config

# Header pattern for a stage-output block: "## <role> — <stage> (<timestamp>)".
# Also tolerates a plain ASCII " - " between role and stage so hand-written
# blocks still parse. The em-dash is what `Task.append_output` writes.
_STAGE_HEADING = re.compile(
    r"^##\s+(?P<role>[\w-]+)\s+[—-]\s+(?P<stage>[\w-]+)\s+\(",
    re.MULTILINE,
)

_TRUTHY_OFF = {"0", "false", "no", "off"}


def should_run(env) -> bool:
    """True unless CURIA_AUTO_DISTILL is explicitly a falsy value.

    Default (unset / empty) is ON — the whole point of the hook is that it
    fires by default; an operator toggles it OFF for tests or debugging.
    """
    val = (env.get("CURIA_AUTO_DISTILL", "") or "").strip().lower()
    return val not in _TRUTHY_OFF


def extract_ask(body: str) -> str:
    """Return the body under the leading `# Ask` heading (empty if absent)."""
    m = re.search(r"^#\s+Ask\s*$", body, flags=re.MULTILINE)
    if not m:
        return ""
    tail = body[m.end():]
    # Stop at the first H2 (the stage-output blocks) or end-of-body.
    end = re.search(r"^##\s+", tail, flags=re.MULTILINE)
    ask = tail[: end.start()] if end else tail
    return ask.strip()


def extract_stage_output(body: str, role: str, stage: str) -> str:
    """Return the body of the LAST `## <role> — <stage> (...)` block, or ""."""
    matches = list(_STAGE_HEADING.finditer(body))
    picked = None
    for m in matches:
        if m.group("role") == role and m.group("stage") == stage:
            picked = m
    if picked is None:
        return ""
    # Body starts on the line AFTER the heading line.
    tail = body[picked.end():]
    line_end = tail.find("\n")
    content = tail[line_end + 1:] if line_end != -1 else ""
    # Stop at the next H2 stage heading, or end-of-body.
    nxt = _STAGE_HEADING.search(content)
    section = content[: nxt.start()] if nxt else content
    return section.strip()


@dataclass(frozen=True)
class GitSummary:
    commits: str  # `git log --oneline base..branch`
    stat: str     # `git log --stat` last-line summary (files changed / +/-)


def git_summary(repo_dir: Path, base_branch: str, task_branch: str) -> GitSummary:
    """Cheap `git log --oneline` + `git diff --stat` between base and the task branch.

    Runs against the repo checkout, not the worktree — the worktree may or may
    not still exist at this point, but the task branch does (it was just merged
    to base). Returns empty strings on any git failure; the outcome doc still
    lands with the ask + spec + verdict, just without the shipped-commits list.
    """
    def _run(argv: list[str]) -> str:
        try:
            r = subprocess.run(
                argv, cwd=str(repo_dir), capture_output=True, text=True, timeout=30,
            )
            return r.stdout.strip() if r.returncode == 0 else ""
        except (subprocess.SubprocessError, OSError):
            return ""

    rev_range = f"{base_branch}..{task_branch}"
    commits = _run(["git", "log", "--oneline", rev_range])
    diff_stat = _run(["git", "diff", "--stat", rev_range])
    # Keep only the summary line (`N files changed, +X, -Y`) — the per-file
    # lines are noise for a retrievable node.
    stat_last = diff_stat.rsplit("\n", 1)[-1] if diff_stat else ""
    return GitSummary(commits=commits, stat=stat_last)


def build_outcome_markdown(task: Task, summary: GitSummary) -> str:
    """Assemble the outcome doc — H2 sections = clean PRISM nodes.

    Sections: Ask, Spec, What shipped, Deploy verdict. Empty sections are
    still emitted (with a `(empty)` placeholder) so the chunker sees the
    same shape every time — never a silent skip.
    """
    ask = extract_ask(task.body) or "(empty)"
    spec = extract_stage_output(task.body, "foreman-architect", "spec") or "(empty)"
    deploy = extract_stage_output(task.body, "ops", "deploy") or "(empty)"
    shipped = _format_shipped(summary)

    return (
        f"# Foreman {task.id} — {task.title}\n"
        f"\n"
        f"## Ask\n\n{ask}\n"
        f"\n"
        f"## Spec\n\n{spec}\n"
        f"\n"
        f"## What shipped\n\n{shipped}\n"
        f"\n"
        f"## Deploy verdict\n\n{deploy}\n"
    )


def _format_shipped(summary: GitSummary) -> str:
    if not summary.commits and not summary.stat:
        return "(no git summary available)"
    parts: list[str] = []
    if summary.commits:
        parts.append("Commits:")
        parts.extend(f"- {line}" for line in summary.commits.splitlines() if line.strip())
    if summary.stat:
        if parts:
            parts.append("")
        parts.append(f"Diff summary: {summary.stat.strip()}")
    return "\n".join(parts)


# --------------------------------------------------------------------------
# I/O orchestrator (called from cli.cmd_tick)
# --------------------------------------------------------------------------
def _hermes_running(container: str) -> bool:
    """Mirror `distill_to_devbrain.sh:34` — is the dev-brain hermes up?"""
    try:
        r = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode != 0:
            return False
        return container in r.stdout.splitlines()
    except (subprocess.SubprocessError, OSError):
        return False


def _run_distill_script(script: Path, artifact: Path, title: str, repo_root: Path) -> tuple[int, str]:
    """Invoke distill_to_devbrain.sh; return (exit_code, combined output)."""
    try:
        r = subprocess.run(
            ["bash", str(script), str(artifact), title],
            cwd=str(repo_root),
            capture_output=True, text=True, timeout=600,
        )
        combined = (r.stdout or "") + (r.stderr or "")
        return r.returncode, combined.strip()
    except subprocess.TimeoutExpired:
        return 124, "distill timed out after 600s"
    except (subprocess.SubprocessError, OSError) as exc:
        return 1, f"distill subprocess error: {exc}"


def auto_distill_outcome(cfg: Config, task: Task, *, env=None) -> None:
    """Distill a done task's outcome into Oryn-0 and append the result to the task.

    Best-effort — every branch appends a body note so the operator can SEE
    what happened. Never mutates task.status; never raises.
    """
    if env is None:
        env = os.environ

    if not should_run(env):
        task.append_output(
            "foreman", "distill",
            "skipped — CURIA_AUTO_DISTILL is off.",
        )
        return

    devbrain_uid = env.get("DEVBRAIN_UID", "0")
    hermes = f"hermes-user-{devbrain_uid}"
    if not _hermes_running(hermes):
        task.append_output(
            "foreman", "distill",
            f"skipped — {hermes} not running; dev-brain unreachable. "
            "The outcome was NOT distilled; distill manually once the dev-brain is up:\n"
            f"  scripts/distill_to_devbrain.sh <outcome-file> \"Foreman {task.id}: {task.title}\"",
        )
        return

    script = cfg.repo_root / "scripts" / "distill_to_devbrain.sh"
    if not script.is_file():
        task.append_output(
            "foreman", "distill",
            f"skipped — distill script not found at {script}.",
        )
        return

    from .runner import worktree_branch  # local import to avoid a cycle
    summary = git_summary(cfg.repo_root, cfg.base_branch, worktree_branch(task))
    markdown = build_outcome_markdown(task, summary)

    outcomes_dir = cfg.state_dir / "outcomes"
    outcomes_dir.mkdir(parents=True, exist_ok=True)
    artifact = outcomes_dir / f"{task.id}.md"
    artifact.write_text(markdown, encoding="utf-8")

    title = f"Foreman {task.id}: {task.title}"
    code, output = _run_distill_script(script, artifact, title, cfg.repo_root)

    if code == 0:
        task.append_output(
            "foreman", "distill",
            f"Distilled outcome into Oryn-0.\n\n"
            f"Artifact: `{artifact.relative_to(cfg.repo_root)}`\n\n"
            f"```\n{output}\n```",
        )
    else:
        task.append_output(
            "foreman", "distill",
            f"distill FAILED (exit {code}) — outcome NOT in Oryn-0. "
            f"Left the artifact for manual re-run:\n"
            f"  scripts/distill_to_devbrain.sh {artifact} \"{title}\"\n\n"
            f"```\n{output}\n```",
        )
