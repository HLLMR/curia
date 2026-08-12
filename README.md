# Curia

**Your AI agent says it works. Make it prove it.**

Curia dispatches a reviewer whose job is to **refute** a change — by running
commands against the real system, not by reading the diff — and returns
`CONFIRMED` / `REFUTED` / `UNVERIFIED`. It fails closed.

> ⚠️ **v0.1 — early.** Extracted 2026-08-12 from the internal tooling it was
> built as. It works; it is not yet packaged for someone else's repo. See
> [Status](#status).

---

## Why this exists

On 2026-08-12 the author spent one working day letting an AI agent build features
and fix bugs on a live system. The agent was **confidently wrong six times**. Every
one was caught — not by the author, and not by tests, but by a second agent pointed
at refuting the first and made to prove its claims with commands.

These are the six. They are the reason this repo exists, and they are the spec for
what a verifier has to catch.

### 1. A fix that was fixed once and missed at its sibling

`provision_user.sh:198` did `chown -R "$USER_DIR" || die`. Run as a non-root user
against any tenant whose containers had ever started, it hard-aborted — because the
Docker daemon materializes bind-mount targets as `root:root` and a non-root process
can never chown them.

**The same bug had been diagnosed and fixed at the other call site three weeks
earlier**, with a comment explaining it. Nobody applied it to line 198.

### 2. A repair tool that would have failed every recovery while printing success

A reconciler recovered orphaned uploads by writing a `local_path` into a job queue.
It wrote **host** paths — but the consumer reads them from *inside* a container,
where that path doesn't exist. Every recovered file would have flipped to `failed`
while the CLI printed `"8/8 orphan(s) enqueued as pending."`

The reviewer caught it by checking whether the path was openable from the
container's mount view. Reading the diff would not have found this.

### 3. A dead surface that looked like a working one

When the agent omitted a required field, the UI mounted a composer whose Send
button was `disabled` — which meant the click handler never fired, so the error
state *never painted*. A silently-mounted, permanently-inert surface with an
`aria-label` promising fields that a read-only view doesn't have.

The reviewer traced the failure end-to-end through the component rather than
accepting "it validates correctly."

### 4. Two guard tests that passed vacuously

A regression test that always passes is worse than no test. The reviewer reverted
each fix and confirmed the test *actually failed* — including by patching a refusal
into a "looks-refused-but-isn't" fall-through, and watching the assertion catch it.

### 5. A config gap that sent one tenant's request to another tenant's backend

`HERMES_HTTP_URL` was never set, so every per-user service fell back to a hardcoded
default pointing at **tenant zero**. Requests carried their own credentials to
someone else's backend.

It survived for months because the prior "live demo" ran against tenant zero, where
the wrong answer is accidentally the right one.

### 6. A deploy tool that reported success while deploying nothing

`deploy_sidecars.sh` printed *"every container is running current source"* — while
watching five named files and not the `connectors/` directory the fix was in.

**A deploy tool whose blind spot reads as success.**

---

## The through-line

> **A fix isn't done until the generator is dead and a guard asserts it stays dead.**

Three obligations per fix: the instance repaired, the mechanism that produces
instances removed, and a test that fails if the shape returns. Five of the six above
were fixes applied at one call site and never at the sibling, with nothing asserting
the shape stayed gone.

## How it differs from AI code review

Existing tools read the diff and comment on it. Curia's reviewer **runs commands on
the running system** — `docker exec`, database queries, disposable git worktrees to
establish a baseline independently, constructed fixtures to prove a guard isn't
vacuous.

It answers *"did this actually work"*, not *"does this code look right."*

## Status

Honest state as of v0.1:

- ✅ Engine works — 1,719 LOC, 86 tests passing
- ✅ Four roles: architect, builder, reviewer, ops — spec → build → review → deploy
- ✅ Fail-closed verdict gates; governance-file allowlist that blocks auto-merge
- ✅ Per-task git worktree isolation, budget caps, arm-gate for unattended runs
- ⚠️ **Not yet portable.** `GOVERNANCE_GLOBS` still hardcodes paths from the repo it
  grew up in; verify commands live in prompts rather than config
- ⚠️ The `marketing` track exists in code but its role files weren't carried over
- ❌ No CI integration yet

**Next:** strip to `curia review <ref>` — one command, one role — with config-driven
verify commands. See [`CLAUDE.md`](CLAUDE.md).

## Install

```bash
git clone https://github.com/HLLMR/Curia.git && cd Curia
pip install -e .
curia --help
```

Requires Python 3.12+ and the [Claude Code](https://claude.com/claude-code) CLI on
`PATH`.

## License

[PolyForm Noncommercial 1.0.0](LICENSE) — free for personal, hobby, research,
education, and nonprofit use. **Company use requires a commercial license**; see
[COMMERCIAL.md](COMMERCIAL.md).
