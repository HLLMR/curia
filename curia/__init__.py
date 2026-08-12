"""Foreman — a thin local orchestrator for role-instructed Claude Code agents.

Foreman runs `claude -p` (Claude Code headless) as one of four pipeline roles
against a plain-markdown task board, grounded in the Curia dev-brain, with
human approval gates. It is a deliberate, lightweight tool — a task queue + an
approval gate + a prompt assembler around `claude -p`, not an agent framework.

See tools/foreman/README.md for usage and tools/foreman/DESIGN.md for the shape.
"""

__version__ = "0.1.0"
