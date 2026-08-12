# Foreman — design

## Goal and non-goals

**Goal:** the smallest correct thing that lets a solo founder run role-instructed
Claude Code agents through a spec→build→review→deploy pipeline, grounded in the
dev-brain, with a human approval gate on anything consequential *and* an
empirical safety check before Foreman itself merges to `main`. A deliberate,
lightweight replacement for Paperclip, whose UX fought a solo founder at every
step.

**Non-goals (explicit):** not an agent framework; no orchestration daemon; no
message bus; no web server; no database; no per-agent runtime. Foreman is a task
queue + an approval gate + a prompt assembler around `claude -p` + a
verdict-gated `git merge`. If a feature would make it a framework, it does not
belong here.

## Architecture

```
board/*.md  ──load──▶  Board / Task            (foreman/board.py)
                          │
                   select_next, gate,           (foreman/pipeline.py,
                   advance, budget,              foreman/pipeline_advance.py)
                   stage→role/permission,
                   WRITING_STAGES
                          │
                   assemble prompt + argv        (foreman/runner.py)
                          │
        DRY-RUN ◀─────────┴─────────▶ LIVE
        print cmd                     git worktree (on main) → claude -p → parse JSON
                                      → ledger.record
                                      → build: commit    on task branch
                                      → other: discard + flag any edits
                                      → deploy + SAFE: merge --no-ff → push
                                      → append output → advance
                          │
                   CLI verbs                      (foreman/cli.py)
```

The board *is* the state. There is no separate store — a task's status, stage,
and accumulated outputs live in its markdown file. `.foreman/` (gitignored) holds
only ephemeral runtime state: the spend ledger and per-task git worktrees.

### Module map

| Module | Responsibility | Purity |
|---|---|---|
| `board.py` | `Task` dataclass, frontmatter parse/serialize, board dir ops, monotonic `next_id` via `board/.next-id` | pure + file I/O |
| `pipeline.py` | `STAGE_ROLE`, `STAGE_PERMISSION`, `WRITING_STAGES`, next-stage, next-task selection, gate, budget | **pure** |
| `pipeline_advance.py` | mutate a Task after a stage succeeds (per-stage approval reset) | **pure** |
| `runner.py` | prompt/argv assembly (pure) + worktree on `main`, `claude -p` exec, JSON parse, verify-only discard, commit on writing stages, deploy `merge_to_base` | pure + subprocess |
| `ledger.py` | per-day spend accumulation on disk | file I/O |
| `config.py` | repo paths + budget + `base_branch` (env-overridable) | I/O at load |
| `cli.py` | argparse + orchestration of the above | I/O |

The pure modules (`pipeline`, `pipeline_advance`, and the builders in `runner`)
are where the decisions live, so the tests can assert real behavior without
mocking Claude.

## Key design decisions

### `claude -p` wiring: `--append-system-prompt`, not `--agents`
The role is delivered by reading the role file's body (frontmatter stripped) and
concatenating the shared **SOUL** in front of it, passed as
`--append-system-prompt`. This is explicit and self-contained: it does not depend
on Claude Code's subagent-invocation semantics or on a particular `.claude/agents/`
name resolving. The dev-brain MCP is wired with `--mcp-config .mcp.json` (the
project config, read-only against `gbrain-user-0`).

### Per-stage permission modes; `plan` is not used
`pipeline.STAGE_PERMISSION` maps each stage to its `--permission-mode`:

| Stage | Mode | Why |
|---|---|---|
| `spec` | `default` (read-only) | The Architect reads + reasons + queries the brain; the spec IS the response text, so no execution is needed. Read-only sandbox is the correct floor. |
| `build` | `bypassPermissions` | The Builder must write files. Confined to the worktree; the change is committed. |
| `review` | `bypassPermissions` | The Reviewer must be able to run tests/commands to verify empirically. Any file edit it leaves is discarded (verify-only). |
| `deploy` | `bypassPermissions` | Ops must run the final safety check. Any file edit is discarded (verify-only). |

`plan` is deliberately never used. Claude Code's `plan` mode writes its output to
a plan file instead of returning it as the response, which orphans it from the
task body — Foreman's whole contract is *the response IS the deliverable, captured
verbatim*.

### Verify-only enforcement — `WRITING_STAGES`
`pipeline.WRITING_STAGES` is the single-element set `{"build"}`. On a successful
live run, `cli.cmd_tick` branches on `is_writing_stage(stage)`:

- writing stage → `runner.commit_worktree` runs `git add -A` + `git commit -m
  "foreman(<id>): <stage> stage — <title>"` on the task branch; the short sha is
  printed to stdout.
- non-writing stage → `runner.discard_worktree_changes` runs `git checkout -- .`
  + `git clean -fd`. If anything was discarded, a `⚠ <role> left edits in the
  worktree — DISCARDED (<stage> is verify-only).` note is appended to the task
  body.

This is what makes a run-capable Reviewer/Ops safe: they can execute tests but
cannot mutate the work they are judging.

### Deploy: verdict-gated auto-merge
The deploy stage is doubly gated. `pipeline.gate_reason` parks a task at
`awaiting-approval` when it reaches `stage: deploy`; `foreman approve <id>`
releases the gate. The next live tick then runs Ops with the deploy-specific
prompt in `runner.build_user_prompt` — Ops runs the empirical safety check and
must end its response with EXACTLY `DEPLOY-VERDICT: SAFE` or
`DEPLOY-VERDICT: UNSAFE`. On SAFE, `runner.merge_to_base` executes (in the main
repo checkout, not Claude):

```
git checkout main
git merge --no-ff -m "deploy(<id>): <title>" foreman/<id>
git push origin main
```

No SAFE line → task set to `blocked`, no merge, branch left for a human. Any
git failure during merge/push → task set to `blocked` with the git error
captured. Only Foreman itself does the merge; Ops has no permission to mutate
anything (verify-only + bypassPermissions is safe precisely because of this
split).

### Monotonic task ids
`Board.next_id` writes a high-water mark to `board/.next-id` (committed) that is
`max(persisted counter, all existing task ids) + 1`. Ids are never recycled,
even if the task file is deleted. Recycling nearly caused a bad merge once — a
new task inherited an existing worktree/branch built on stale code — so the
counter has to survive deletion.

### Task branches are based on `main`, not HEAD
`Config.base_branch` defaults to `main`, overridable via `FOREMAN_BASE_BRANCH`.
`runner.ensure_worktree` uses that base when creating a new branch, so a task
branch is always `main + its own delta` and never inherits whatever transient
state your checkout happened to be on. Existing branches are reused across the
task's stages (spec → build → review → deploy all share one worktree).

### Approval is per-stage
A single `approved_at` timestamp releases only the task's *current* gate;
`advance_after_success` clears it. This is what makes the `deploy` gate reliable
even for a task that was approved earlier for a `needs_approval` spec gate — the
founder always signs off on the outward-facing step separately. (See
`test_advance_then_deploy_regates`.)

### DRY-RUN is the default, and it mutates nothing
`foreman tick` with no flag prints the exact command and returns without touching
the board, the ledger, or git. Only `--live` creates/uses a worktree, spends
money, and advances state. This mirrors the project's silent-failure doctrine:
the dangerous path is opt-in and loud.

### Budget is checked *before* spending, worst-case
A live tick is refused if `spent_today + per_tick_cap > per_day_cap`, using the
per-tick cap as a conservative estimate (we don't know a run's cost until it
finishes). After the run, the *actual* reported `total_cost_usd` is recorded.
This can't over-spend the day cap by more than one tick's cap.

### Fail-loud
A `claude -p` run that exits non-zero or reports `is_error` sets the task to
`blocked` with the error captured in the body. A missing `DEPLOY-VERDICT: SAFE`
on the deploy stage does the same. A run is never assumed to have worked; a
task only advances on an observed success. (Alive ≠ working.)

## Resolved design forks

- **`architect` name collision.** `.claude/agents/architect.md` already exists as
  a live FleetView agent type (the Curia "Chief Architect" — ADR steward, heavy
  plan-mode role). Rather than clobber a working config OR reuse a role whose
  habits fight the Foreman contract, Foreman ships its own lean
  **`foreman-architect.md`** for the `spec` stage. The stage→role map points
  `spec → foreman-architect`. This keeps the Chief Architect untouched for its
  existing consumers while giving Foreman a read-only spec role that returns
  its output as the response text (which the task body captures) instead of
  orphaning it to a plan file.
- **`needs_approval` scope.** Chosen to gate *every* stage of a flagged task
  (fail-closed / conservative) rather than only the first. The demo task sets
  it `false` so the common path flows freely; sensitive tasks pay the safe cost.
- **Worktree for all live runs, not just build.** Every live tick uses a worktree
  (uniform, harmless, keeps any surprise write off the founder's checkout), but
  the *effect* differs by stage: `build` keeps its commit on the task branch;
  `spec`/`review`/`deploy` are verify-only and any edit they leave is discarded
  and flagged.
- **Reviewer/Ops permission mode.** The tension was between "read-only makes
  them safe" and "they must run tests to verify empirically." Resolved by
  `bypassPermissions` for run capability + `WRITING_STAGES` enforcement to
  guarantee non-persistence. This is what closes the disease this project
  exists to prevent — a Reviewer/Ops that says "looks good" without executing
  the thing.

## Deliberately deferred (designed on paper, not yet built)

### 1. Tiny local read-only web dashboard
A single-file, localhost-only, read-only view of the board — the same data
`foreman status` prints, rendered as HTML with a 5s auto-refresh. Shape: a
stdlib `http.server` handler that calls `Board.load()` and renders a table;
bind `127.0.0.1` only; **no mutation endpoints** (approvals stay on the CLI,
where the human-in-the-loop line is). ~1 small module. Deferred because the
terminal view is sufficient for population-one and a web surface is new attack
area for no current gain.

### 2. GitHub-issues board backend
Swap the `board/*.md` store for GitHub issues: labels carry `stage`/`status`,
issue body carries the ask + stage outputs, `needs_approval` is a label,
approval is a comment/label toggle. Shape: a `BoardBackend` protocol with two
implementations (`MarkdownBoard`, `GitHubBoard`) behind the same `Board`
interface `cli.py` already uses; `gh` CLI for transport (no new dep). Deferred
because the markdown board is zero-infra and perfectly good solo; the GitHub
backend earns its keep only when more than one human watches the board.

Each deferral is a seam the current code already respects (the CLI only touches
`Board`/`Task`), so neither requires a rewrite to add later.

## Shipped since MVP

- **Per-stage permission modes + verify-only enforcement.** The MVP briefly
  described a single mode; the current runtime is `STAGE_PERMISSION` +
  `WRITING_STAGES`.
- **Monotonic task ids** (`board/.next-id`) — added after a near-miss where a
  recycled id inherited a stale worktree.
- **Task branches based on `main`** via `Config.base_branch` /
  `FOREMAN_BASE_BRANCH`, not on whatever HEAD you happened to be on.
- **Auto-commit of build output** on the task branch (`commit_worktree`).
- **Deploy auto-merge on `DEPLOY-VERDICT: SAFE`** (`merge_to_base`) — the
  founder approves; Foreman does the mechanical merge only on an explicit safe
  verdict from Ops. Anything else → blocked.
- **Systemd timer for autonomous ticks** — shipped in `tools/foreman/systemd/`
  and ships **disabled by default**. Enabling it is itself a consequential
  action per the Ops rule ("recurring ≠ small").
