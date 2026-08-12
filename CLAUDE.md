# Curia — agent context

**Read this before doing anything. Then read [`DECISIONS.md`](DECISIONS.md).**

## What this repo is

**Curia is an adversarial verification gate for AI-generated code.** You point it
at a change an AI agent produced; it dispatches a reviewer whose job is to
*refute* the change by running commands against the real system, and it returns
`CONFIRMED` / `REFUTED` / `UNVERIFIED`. It fails closed.

It is **not** a code-review bot that reads diffs. Its differentiator is that it
verifies *empirically on the running system* — `docker exec`, DB queries,
disposable git worktrees for baselines, constructed fixtures to prove a guard
isn't vacuous.

## What this repo is NOT — do not resurrect these

- **Not a personal AI assistant / memory platform.** That was the previous
  incarnation of "Curia" (repo: `HLLMR/curia-app`, being archived 2026-08-12).
  Its strategy docs are superseded by `DECISIONS.md` here. If you find yourself
  reading a doc about brains, tenants, PRISM, Roz, connectors or portals, you are
  reading the archived platform — it does not govern this repo.
- **Not an agent "org."** The archived platform contained *Paperclip*, a
  heavyweight agent-org (hire agents, org charts, GUI config, budgets). It failed
  and its own successor's README says it "fought a solo founder at every step."
  **Curia is a gate, not an org.** If org features start appearing, it has become
  Paperclip again. Guard this boundary.

## Layout

```
curia/        the engine (~1,719 LOC) — board, pipeline, runner, cli
roles/        the agent role definitions + SOUL.md (loaded into every prompt)
tests/        86 tests, all passing
docs/         DESIGN.md (how the engine works), OPERATING.md (how to drive it)
DECISIONS.md  WHY this exists. The pivot record. Supersedes archived strategy docs.
TEARDOWN.md   Point A -> Point B for decommissioning the old platform.
```

## Working rules

- **Verify before asserting.** The founder has been burned repeatedly by confident
  agents that were wrong. Run the command. Read the file. If you did not check it,
  say you did not check it. "I don't know" is a complete answer.
- **Never fabricate a quote, a record, or a number.** Do not paraphrase someone and
  present it as what they said. If you cite something, re-read it first.
- **Oryn is "it"** — never "she/her." (Oryn is the assistant from the archived
  platform; the name still appears in `roles/SOUL.md`.)
- **A fix isn't done until the generator is dead and a guard asserts it stays dead.**
  Three obligations per fix: the instance repaired, the mechanism that creates
  instances removed, and a test that fails if the shape returns. Five separate
  bugs on 2026-08-12 were fixes applied at one call site and not its sibling.
- **Don't leave doc debris.** The single most-repeated failure of the previous
  platform was decisions made in chat, never written down, so the next agent
  contradicted a two-day-old decision using a two-month-old document. If a
  decision is made, it goes in `DECISIONS.md`.

## State of the port (2026-08-12)

Extracted from `HLLMR/curia-app` `tools/foreman` + its role files. Package renamed
`foreman` -> `curia`; env prefix `FOREMAN_` -> `CURIA_`; state dir `.foreman` ->
`.curia`; roles now resolve to `roles/` instead of `.claude/agents/` and
`docs/paperclip/`. 86 tests pass.

**Resolved since the port:**

- **The dev-brain dependency is gone.** All five role files and `runner.py` used to
  mandate "query the dev-brain" as step 1 — an MCP server that ran on the destroyed
  platform host. The checkpoint now grounds in this repo's own decision record and
  git. MCP is **optional**: `--mcp-config` is passed only when `.mcp.json` exists,
  so a repo that brings its own MCP still gets it. Guarded by
  `tests/test_mcp_is_optional.py` (5 tests, verified non-vacuous by reverting).

**Known residue, deliberately not yet changed** (behavior changes, not mechanical
renames — do these consciously, not silently):

1. The spec role is still named `foreman-architect` (`roles/foreman-architect.md`,
   referenced in `curia/pipeline.py` `STAGE_ROLE`).
2. `GOVERNANCE_GLOBS` in `curia/pipeline.py` still lists archived-platform paths
   (`hermes/action_*`, `curia/router.py`, `portal/...`). For a general-purpose tool
   this must become **config-driven**, not hardcoded.
3. The `marketing` track exists in `pipeline.py` but its four role files were
   deliberately NOT carried over. Using `--track marketing` will fail. Remove the
   track or restore the roles — decide, don't leave it half-alive. Note the other
   half of the same break: `editor.md` verified copy against `docs/THESIS.md`,
   which is in `salvage/docs/`. Restoring one without the other repeats the bug.
4. `curia/distill.py` writes session outcomes to the dead dev-brain MCP. Unlike the
   roles it was not rewired — it has no substitute yet. Decide: drop it, or point
   it at a local file.

## `salvage/` is not part of the product

`salvage/` holds ~1,700 lines pulled off the platform host before it was destroyed.
It is **not imported, not tested, not in CI, and not on the package path.** Nothing
leaves it without being rewritten — copying a file out of `salvage/` unexamined is
how the archived platform's coupling gets back in. Read `salvage/README.md` for
what's there, and for the list of what was deliberately *not* carried (so it does
not get re-litigated).

## The next task

Per `DECISIONS.md`: **strip the pipeline down to `curia review <ref>` — one command,
one role** (the reviewer), make the verify commands config-driven rather than baked
into prompts, and write the README as the six case studies. Ship that. Post it once.
**Build nothing else until someone asks "can this block our merges?"** — that
question is the market research and it pre-qualifies the asker as a buyer.
