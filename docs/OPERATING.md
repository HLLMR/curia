# Foreman — OPERATING procedure (how the lead agent drives the build org)

`DESIGN.md` is how the *engine* works. This is how **you, the lead agent, actually
run the org day to day** — the workflow the founder expects, written down so no
successor has to be taught it from his memory again.

## The mental model: the roles are your STAFF, not an autopilot

Foreman gives you four role-instructed agents — **Architect, Builder, Reviewer,
Ops** (`.claude/agents/{foreman-architect,builder,reviewer,ops}.md`). You dispatch
them **deliberately, one stage at a time, via the Agent tool**, verifying between
each. You are the operator; they are staff.

`foreman tick` (the autonomous loop) is the *optional* autopilot — it is DRY-RUN
by default and **arm-gated** (frozen unless you `foreman arm`). The founder's
rhythm is **hand-driven, not armed**: keep Foreman **disarmed** when idle; reach
for `tick`/`--live` only when you deliberately want unattended runs. Hand-driving
is why a session flows instead of burning budget on autopilot.

`foreman status` shows the board; but the board is the intended **queue**, and it
**lags git** (hand-driven work leaves shipped tasks reading `blocked/spec`). Git is
truth — reconcile stale rows, never report them as contradictions.

## Before ANY task: consult Oryn-0 (the dev-brain checkpoint)

Non-negotiable first step, and the one most often skipped: **ask the dev-brain
"have we already decided / tried / rejected this?"** before speccing or building.
It flags; **git confirms** (the brain is a thin, sometimes-stale index — verify
what it returns). The Architect role does this for its stage; you do it for the
task as a whole.

```
# MCP (native): mcp__dev-brain__query / recall / search
# or drive it directly from any cwd:
docker exec -i gbrain-user-0 gbrain query "<the thing you're about to build>"
```

Re-deriving a decision the org already made **is** the drift this project exists
to cure. Check first.

## The pipeline, per task — spec → build → review → deploy

Run each stage as a dispatched sub-agent. **Do not skip the spec stage** — a
builder with no Architect spec is the single biggest way work goes sideways.

1. **spec — dispatch `foreman-architect`** (read-only). It grounds in the brain +
   the actual code, and returns a spec (WHAT/WHY/blast-radius/acceptance criteria)
   ending in **`SPEC-VERDICT: BUILDABLE`** or **`SPLIT`**. *This is your
   review-before-you-pay-to-build gate.* If `SPLIT`, break the task into the
   sub-tasks it names and run each through the pipeline. A vague or wrong spec
   caught here costs nothing; caught after the build it costs a cycle.

2. **build — dispatch `builder`** on a branch cut from `main`. **One builder at a
   time in the working tree** — two concurrent file-editing builders checkout /
   stash / bleed across each other's branches and corrupt both (use
   `isolation:'worktree'` if you must parallelize). The builder makes the
   *smallest correct change* to the spec, blast-radius-checked, and self-verifies
   that it builds.

3. **review — dispatch `reviewer`** (read-only, verify-only). It **empirically**
   proves the acceptance criteria on the running system and returns
   **`REVIEW-VERDICT: CONFIRMED / REFUTED / UNVERIFIED`**. This is the guard against
   the project's defining disease — *work that reports success without being real.*
   REFUTED or UNVERIFIED → back to build; **do not merge on a builder's self-report.**
   Give reviewers this rule: inspect via `git show`/`git diff`, don't `git checkout`
   (it moves HEAD in the shared tree).

4. **deploy — dispatch `ops`** (or do it yourself). Ops owns the *running* system:
   it lands the change and **verifies the fix took effect on the box** (a commit is
   not a deploy; bind-mounted sidecars need `deploy_sidecars.sh` to re-read source),
   ending in **`DEPLOY-VERDICT: SAFE / UNSAFE`**. Anything consequential /
   irreversible / outward-facing it **stages for founder approval**, never
   auto-executes.

### Why the order is spec → build → review → deploy (and the Review-vs-Operator question)

- **Review is before Deploy on purpose:** you prove the change is *real* (Reviewer)
  **before** you land it and prove it *took effect* (Ops). Two different checks —
  "is the artifact correct?" then "did it deploy without drift?" — in the only order
  that makes sense.
- **"Shouldn't the spec be reviewed before build?"** It is — by the Architect's own
  `SPEC-VERDICT: BUILDABLE/SPLIT` self-gate. A *separate* spec-review stage
  (Architect → Review → Build → Operate) is a **real open proposal** the founder has
  floated; it's a **governance change to the pipeline order** and needs its own task
  + founder ratification (it edits `pipeline.py`/`board.py` = GOVERNANCE_GLOBS).
  **Don't silently re-order the pipeline** — raise it as a task; don't improvise.

## Merge discipline (this is where the founder has caught mistakes)

- **You merge to `main`, after CONFIRMED, per deliverable.** `--no-ff`. Never let
  one deliverable ride into main on another deliverable's verdict — each gets its
  own green review. (This exact shortcut got called out mid-session; don't repeat it.)
- **Governance hand-merge.** `governance_touched()` flags files in
  `GOVERNANCE_GLOBS` — Foreman's own `*.py`, `.claude/agents/*.md`, the safety/auth
  layer, and (should be) the strategy docs `NORTH-STAR.md`/`THESIS.md`. Foreman must
  **not** auto-merge its own governor (ADR-046 A2). A branch touching those is
  **hand-merged by the founder** — you build + review + push the branch and hand it over.
- **Keep the repo clean.** No uncommitted fragments left lying around; prune merged
  branches + worktrees; reconcile the board rows for what shipped.

## Safety rails (always on)

- **Test only on the disposable slot `user_id=99`**, in `/tmp/curia-test-*/`. Never
  run destructive tests against a real tenant (0/1/2/3) or real user data.
- **No autonomous irreversible ops** — generate the script for human review/execution;
  never auto-run `cryptsetup`/`dd`/`mkfs`/`DROP TABLE`/a live-tenant reprovision. The
  auto-mode classifier will (correctly) block a bundled live-infra mutation — that's a
  feature; hand it to the founder.
- **Secrets** live in `/srv/curia/secrets/.env` (600) — never echo/log/commit them.
- Keep Foreman **disarmed** between deliberate autonomous runs.

## Close-out (every session / decision boundary)

- **Distill to Oryn-0** via `scripts/distill_to_devbrain.sh <file.md> "Plain ASCII Title"`
  (punctuation like `()`/`;`/`+` breaks its metadata JSON). Distillation is
  **additive, not corrective** — correcting a source doc adds nodes but does NOT
  retract the stale one; after a supersede, **query the brain as a fresh agent would
  and fix whatever stale node still outranks the truth** (`put_page` in place, never delete).
- **Regenerate** `docs/ops/system-state-of-record.md` (`scripts/state_of_record.py --write`)
  after any live change; don't hand-narrate state.
- Superseding a plan-of-record is a **sweep**: banner the doc AND its upstream anchors
  (`NORTH-STAR`, ship-bar, and any `.claude/agents/*.md` that cite it) AND the curated
  git-feed set — not just the in-flight plan.
