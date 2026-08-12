"""Guards: the engine must run with no MCP server, and no role may mandate one.

Curia grew up inside a platform that ran a `dev-brain` MCP server on the same
host. That host is being destroyed. Two failure shapes have to stay dead:

1. `--mcp-config` passed for a file that does not exist — `claude -p` fails at
   launch, so *every* stage dies before it starts.
2. A role file whose checkpoint instructs "query the dev-brain, no exceptions"
   while no such server exists — the role's mandated first step is a dead tool
   call, and the model either stalls or invents the answer.

The generator for both was the assumption that the brain is always present. Both
tests assert the shape stays gone in a repo that supplies no `.mcp.json`.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from curia.config import Config
from curia.runner import build_claude_argv

ROLES_DIR = Path(__file__).resolve().parent.parent / "roles"


def _cfg(tmp_path: Path, mcp_name: str) -> Config:
    """A Config identical to the real one except for where mcp_config points."""
    return replace(Config.load(), mcp_config=tmp_path / mcp_name)


def test_argv_omits_mcp_flag_when_no_config_file(tmp_path: Path) -> None:
    argv = build_claude_argv(_cfg(tmp_path, "absent.json"), "u", "s", "default")
    assert "--mcp-config" not in argv


def test_argv_includes_mcp_flag_when_config_exists(tmp_path: Path) -> None:
    """The escape hatch still works — a repo that brings its own MCP gets it."""
    present = tmp_path / "present.json"
    present.write_text("{}")
    argv = build_claude_argv(_cfg(tmp_path, "present.json"), "u", "s", "default")
    assert "--mcp-config" in argv
    assert str(present) in argv


def test_argv_is_still_a_valid_claude_invocation_without_mcp(tmp_path: Path) -> None:
    """Dropping the flag must not disturb the flags around it."""
    argv = build_claude_argv(_cfg(tmp_path, "absent.json"), "system", "user", "default")
    assert argv[:3] == ["claude", "-p", "user"]
    assert argv[argv.index("--permission-mode") + 1] == "default"
    assert argv[argv.index("--output-format") + 1] == "json"


def test_no_role_declares_a_dev_brain_tool() -> None:
    """Frontmatter must not allowlist tools from a server that isn't there."""
    offenders = [
        p.name for p in ROLES_DIR.glob("*.md") if "mcp__dev-brain__" in p.read_text()
    ]
    assert offenders == [], f"roles still declare dev-brain tools: {offenders}"


def test_no_role_instructs_querying_the_dev_brain() -> None:
    """A mandated first step that cannot execute is worse than no instruction."""
    pattern = re.compile(r"dev[-_]brain", re.IGNORECASE)
    offenders = [p.name for p in ROLES_DIR.glob("*.md") if pattern.search(p.read_text())]
    assert offenders == [], f"roles still instruct dev-brain use: {offenders}"
