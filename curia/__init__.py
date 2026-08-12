"""Curia — an adversarial verification gate for AI-generated code.

Curia runs `claude -p` (Claude Code headless) as one of four pipeline roles
against a plain-markdown task board, with fail-closed verdict gates and human
approval gates. It is a deliberate, lightweight tool — a task queue + an approval
gate + a prompt assembler around `claude -p`, not an agent framework.

See README.md for usage and docs/DESIGN.md for the shape.
"""

__version__ = "0.1.0"
