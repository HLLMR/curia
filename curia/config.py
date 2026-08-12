"""Foreman configuration — repo paths and budget caps.

Everything is derived from the repo root (found via `git rev-parse`, falling
back to the tree this file lives in). Budget caps and a few knobs are overridable
via environment variables so the founder can tune without editing code.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


def _find_repo_root() -> Path:
    """Repo root via git; fall back to the ancestor that contains .claude/."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parent,
        )
        return Path(out.stdout.strip())
    except (subprocess.CalledProcessError, FileNotFoundError):
        # Walk up looking for the .claude marker.
        here = Path(__file__).resolve()
        for parent in here.parents:
            if (parent / ".claude").is_dir():
                return parent
        return here.parents[2]


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    repo_root: Path
    board_dir: Path
    agents_dir: Path
    state_dir: Path          # gitignored foreman runtime state (ledger, worktrees)
    worktree_base: Path
    ledger_path: Path
    mcp_config: Path
    soul_path: Path
    # Integration branch every task worktree is based on, so a task branch is
    # always `main` + its own delta (never a stale HEAD). Override for a fork.
    base_branch: str
    # Safety / cost knobs
    budget_per_tick_usd: float
    budget_per_day_usd: float
    # Max wall-clock for one `claude -p` stage before it is treated as a failed
    # (too-large) run. The real fix for a timeout is splitting the work, not
    # raising this — but it is tunable for a genuinely-atomic large stage.
    exec_timeout_s: int

    @staticmethod
    def load() -> "Config":
        root = _find_repo_root()
        state = root / ".curia"
        return Config(
            repo_root=root,
            board_dir=root / "board",
            agents_dir=root / "roles",
            state_dir=state,
            worktree_base=state / "worktrees",
            ledger_path=state / "ledger.json",
            mcp_config=root / ".mcp.json",
            soul_path=root / "roles" / "SOUL.md",
            base_branch=os.environ.get("CURIA_BASE_BRANCH", "main"),
            budget_per_tick_usd=_env_float("CURIA_BUDGET_TICK_USD", 2.0),
            budget_per_day_usd=_env_float("CURIA_BUDGET_DAY_USD", 5.0),
            exec_timeout_s=int(_env_float("CURIA_EXEC_TIMEOUT_S", 900.0)),
        )
