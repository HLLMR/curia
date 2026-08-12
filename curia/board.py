"""The task board — parse/serialize plain-markdown task files with YAML frontmatter.

A task file is:

    ---
    <yaml frontmatter>
    ---
    <free-text body>

The frontmatter is a fixed set of fields (see FIELD_ORDER); the body is the ask
plus each stage's appended output. Parse and serialize round-trip: reading a file
and writing it back unchanged produces byte-identical frontmatter field order and
a preserved body.
"""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import yaml

STATUSES = ("todo", "in-progress", "awaiting-approval", "blocked", "done")
STAGES = ("spec", "build", "review", "deploy")

# The tracks Foreman can run a task on. Same 4 stage KEYS for every track
# (spec/build/review/deploy) — a track maps different ROLES onto those slots
# (see pipeline.STAGE_ROLE); it never introduces new stage strings.
TRACKS = ("code", "marketing")

# Serialized frontmatter field order — kept fixed so round-trips are stable.
FIELD_ORDER = (
    "id",
    "title",
    "status",
    "stage",
    "role",
    "track",
    "needs_approval",
    "created",
    "approved_at",
)

_FRONTMATTER_DELIM = "---"


class BoardError(Exception):
    """Malformed task file or invalid board state."""


@dataclass
class Task:
    id: str
    title: str
    status: str
    stage: str
    role: str
    track: str = "code"
    needs_approval: bool = False
    created: str = ""
    approved_at: str | None = None
    body: str = ""
    path: Path | None = None

    # --- derived helpers -------------------------------------------------
    @property
    def approved(self) -> bool:
        return bool(self.approved_at)

    @property
    def is_actionable(self) -> bool:
        """A tick will pick up only todo/in-progress tasks."""
        return self.status in ("todo", "in-progress")

    def validate(self) -> None:
        if self.status not in STATUSES:
            raise BoardError(f"{self.id}: invalid status {self.status!r}")
        if self.stage not in STAGES:
            raise BoardError(f"{self.id}: invalid stage {self.stage!r}")
        if self.track not in TRACKS:
            raise BoardError(f"{self.id}: invalid track {self.track!r}")
        if not self.id:
            raise BoardError("task is missing an id")

    # --- (de)serialization ----------------------------------------------
    @classmethod
    def parse(cls, text: str, path: Path | None = None) -> "Task":
        fm, body = _split_frontmatter(text)
        try:
            data = yaml.safe_load(fm) or {}
        except yaml.YAMLError as exc:  # pragma: no cover - defensive
            raise BoardError(f"bad YAML frontmatter in {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise BoardError(f"frontmatter is not a mapping in {path}")
        try:
            task = cls(
                id=str(data["id"]),
                title=str(data.get("title", "")),
                status=str(data["status"]),
                stage=str(data["stage"]),
                role=str(data.get("role", "")),
                track=str(data.get("track", "code")),
                needs_approval=bool(data.get("needs_approval", False)),
                created=_as_str(data.get("created", "")),
                approved_at=_as_opt_str(data.get("approved_at")),
                body=body,
                path=path,
            )
        except KeyError as exc:
            raise BoardError(f"missing required frontmatter field {exc} in {path}") from exc
        task.validate()
        return task

    def to_text(self) -> str:
        lines = [_FRONTMATTER_DELIM]
        for key in FIELD_ORDER:
            value = getattr(self, key)
            lines.append(f"{key}: {_yaml_scalar(value)}")
        lines.append(_FRONTMATTER_DELIM)
        text = "\n".join(lines) + "\n"
        body = self.body
        if body:
            # Exactly one blank line between frontmatter and body.
            text += "\n" + body.lstrip("\n")
            if not text.endswith("\n"):
                text += "\n"
        return text

    def append_output(self, role: str, stage: str, content: str, *, now: str | None = None) -> None:
        """Append a stage's output to the body under a dated heading."""
        stamp = now or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        block = f"\n## {role} — {stage} ({stamp})\n\n{content.strip()}\n"
        self.body = self.body.rstrip("\n") + "\n" + block


# --------------------------------------------------------------------------
# Frontmatter splitting + scalar formatting
# --------------------------------------------------------------------------
def _split_frontmatter(text: str) -> tuple[str, str]:
    stripped = text.lstrip("\n")
    if not stripped.startswith(_FRONTMATTER_DELIM):
        raise BoardError("task file does not start with a '---' frontmatter block")
    # Drop the opening delimiter line, then split on the next delimiter line.
    after_open = stripped[len(_FRONTMATTER_DELIM):].lstrip("\n")
    end = _find_delim_line(after_open)
    if end is None:
        raise BoardError("frontmatter block is not closed with '---'")
    fm = after_open[:end]
    body = after_open[end:]
    # Remove the closing delimiter line from the body.
    body = body.split("\n", 1)[1] if "\n" in body else ""
    return fm, body.lstrip("\n")


def _find_delim_line(text: str) -> int | None:
    idx = 0
    for line in text.splitlines(keepends=True):
        if line.strip() == _FRONTMATTER_DELIM:
            return idx
        idx += len(line)
    return None


def _yaml_scalar(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    s = str(value)
    # Quote when the value could be misread as YAML structure.
    if s != s.strip() or s[:1] in "!&*?|>%@`\"'#[]{}," or ": " in s or s.endswith(":"):
        return yaml.safe_dump(s, default_flow_style=True).strip()
    return s


def _as_str(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.isoformat()
    return str(value)


def _as_opt_str(value) -> str | None:
    if value is None or value == "":
        return None
    return _as_str(value)


# --------------------------------------------------------------------------
# Board directory operations
# --------------------------------------------------------------------------
@dataclass
class Board:
    dir: Path
    tasks: list[Task] = field(default_factory=list)

    @classmethod
    def load(cls, board_dir: Path) -> "Board":
        tasks: list[Task] = []
        for p in sorted(board_dir.glob("*.md")):
            if p.name.upper() == "README.MD":
                continue
            tasks.append(Task.parse(p.read_text(), path=p))
        return cls(dir=board_dir, tasks=tasks)

    def get(self, task_id: str) -> Task | None:
        for t in self.tasks:
            if t.id == task_id:
                return t
        return None

    def next_id(self) -> str:
        """Next TASK-NNNN id — monotonic, never recycled.

        A high-water-mark persisted in board/.next-id (committed) keeps ids
        unique even after a task file is deleted. Recycling an id would make a
        new task inherit a *different*, already-existing worktree/branch built
        on stale code — a real bug that nearly caused a bad merge.
        """
        counter = self.dir / ".next-id"
        last = 0
        if counter.exists():
            try:
                last = int(counter.read_text().strip())
            except ValueError:
                last = 0
        existing = [
            int(t.id[len("TASK-"):])
            for t in self.tasks
            if t.id.startswith("TASK-") and t.id[len("TASK-"):].isdigit()
        ]
        n = max([last, *existing]) + 1
        counter.write_text(f"{n}\n")
        return f"TASK-{n:04d}"

    def save(self, task: Task) -> Path:
        if task.path is None:
            task.path = self.dir / f"{task.id}-{_slug(task.title)}.md"
        task.path.write_text(task.to_text())
        return task.path


def _slug(title: str) -> str:
    out = []
    for ch in title.lower():
        if ch.isalnum():
            out.append(ch)
        elif ch in " -_":
            out.append("-")
    slug = "".join(out).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return (slug or "task")[:60]


def iter_tasks(tasks: Iterable[Task]) -> list[Task]:
    return list(tasks)
