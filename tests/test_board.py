"""Board parse/serialize — round-trip and edge cases."""

import textwrap

import pytest

from curia.board import Board, BoardError, Task

SAMPLE = textwrap.dedent(
    """\
    ---
    id: TASK-0007
    title: Do a small safe thing
    status: in-progress
    stage: build
    role: builder
    needs_approval: false
    created: 2026-07-27
    approved_at:
    ---

    # Ask

    The original ask body.

    ## builder — build (2026-07-27 10:00 UTC)

    Some appended output.
    """
)

MARKETING_SAMPLE = textwrap.dedent(
    """\
    ---
    id: TASK-0008
    title: Draft the landing page hero
    status: in-progress
    stage: build
    role: copywriter
    track: marketing
    needs_approval: false
    created: 2026-07-27
    approved_at:
    ---

    # Ask

    The original ask body.

    ## copywriter — build (2026-07-27 10:00 UTC)

    Some appended output.
    """
)


def test_parse_reads_all_fields():
    t = Task.parse(SAMPLE)
    assert t.id == "TASK-0007"
    assert t.title == "Do a small safe thing"
    assert t.status == "in-progress"
    assert t.stage == "build"
    assert t.role == "builder"
    assert t.needs_approval is False
    assert t.created == "2026-07-27"
    assert t.approved_at is None
    assert "The original ask body." in t.body
    assert "Some appended output." in t.body


def test_round_trip_is_stable():
    t = Task.parse(SAMPLE)
    once = t.to_text()
    twice = Task.parse(once).to_text()
    assert once == twice
    # Body content survives the round trip.
    assert "The original ask body." in twice
    assert "## builder — build" in twice


def test_needs_approval_bool_round_trips_true():
    t = Task.parse(SAMPLE)
    t.needs_approval = True
    reparsed = Task.parse(t.to_text())
    assert reparsed.needs_approval is True


def test_approved_at_round_trips():
    t = Task.parse(SAMPLE)
    t.approved_at = "2026-07-27 12:00 UTC"
    reparsed = Task.parse(t.to_text())
    assert reparsed.approved_at == "2026-07-27 12:00 UTC"
    assert reparsed.approved is True


def test_invalid_status_rejected():
    bad = SAMPLE.replace("status: in-progress", "status: gremlin")
    with pytest.raises(BoardError):
        Task.parse(bad)


def test_invalid_stage_rejected():
    bad = SAMPLE.replace("stage: build", "stage: wobble")
    with pytest.raises(BoardError):
        Task.parse(bad)


def test_invalid_track_rejected():
    bad = SAMPLE.replace(
        "role: builder\nneeds_approval: false",
        "role: builder\ntrack: gremlin\nneeds_approval: false",
    )
    with pytest.raises(BoardError):
        Task.parse(bad)


# --- track (PDR-012 marketing) --------------------------------------------
def test_parse_defaults_track_to_code_when_absent():
    t = Task.parse(SAMPLE)
    assert t.track == "code"


def test_parse_reads_marketing_track():
    t = Task.parse(MARKETING_SAMPLE)
    assert t.track == "marketing"
    assert t.role == "copywriter"


def test_marketing_round_trip_is_stable():
    t = Task.parse(MARKETING_SAMPLE)
    once = t.to_text()
    twice = Task.parse(once).to_text()
    assert once == twice
    assert "track: marketing" in once


def test_missing_frontmatter_rejected():
    with pytest.raises(BoardError):
        Task.parse("no frontmatter here\n")


def test_append_output_adds_dated_heading():
    t = Task.parse(SAMPLE)
    t.append_output("reviewer", "review", "CONFIRMED: it works.", now="2026-07-27 11:00 UTC")
    assert "## reviewer — review (2026-07-27 11:00 UTC)" in t.body
    assert "CONFIRMED: it works." in t.body


def test_title_with_colon_survives_round_trip():
    t = Task.parse(SAMPLE)
    t.title = "Fix: the thing: with colons"
    reparsed = Task.parse(t.to_text())
    assert reparsed.title == "Fix: the thing: with colons"


def test_board_load_and_next_id(tmp_path):
    (tmp_path / "TASK-0001-a.md").write_text(SAMPLE.replace("TASK-0007", "TASK-0001"))
    (tmp_path / "TASK-0003-b.md").write_text(SAMPLE.replace("TASK-0007", "TASK-0003"))
    (tmp_path / "README.md").write_text("# not a task\n")
    board = Board.load(tmp_path)
    assert len(board.tasks) == 2
    assert board.next_id() == "TASK-0004"
    assert board.get("TASK-0003") is not None


def test_next_id_never_recycles_after_deletion(tmp_path):
    # The bug this guards: deleting the highest task file must NOT let a new
    # task reclaim that id (which would inherit a different task's stale
    # worktree/branch). A committed high-water-mark (.next-id) prevents it.
    (tmp_path / "TASK-0001-a.md").write_text(SAMPLE.replace("TASK-0007", "TASK-0001"))
    reserved = Board.load(tmp_path).next_id()      # -> TASK-0002, writes .next-id
    assert reserved == "TASK-0002"
    # now delete every task file and reload with an empty board
    (tmp_path / "TASK-0001-a.md").unlink()
    board = Board.load(tmp_path)
    assert board.tasks == []
    # old code would recycle to TASK-0001; the counter keeps ids climbing
    assert board.next_id() == "TASK-0003"


def test_board_save_creates_slugged_filename(tmp_path):
    board = Board.load(tmp_path)
    t = Task(id="TASK-0001", title="A New Task!", status="todo", stage="spec", role="architect", created="2026-07-27")
    path = board.save(t)
    assert path.parent == tmp_path
    assert path.name == "TASK-0001-a-new-task.md"
    assert Task.parse(path.read_text()).id == "TASK-0001"
