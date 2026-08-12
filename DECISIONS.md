# Curia — the pivot record

**Written 2026-08-12.** This document exists because the single most-repeated
failure of the last two months is that decisions get made in a chat thread and
then vanish — the next agent reads a doc from two months ago, contradicts a
decision from two days ago, and the founder re-explains everything again. This
file is the durable record so that does not happen to THIS decision.

If you are an agent reading this: **this supersedes every strategy document in
the archived platform repo.** Do not re-derive the positioning. Do not resurrect
the old plan. Read this first and take it as settled unless the founder says
otherwise.

---

## The decision

**Curia is no longer a personal AI assistant platform. Curia is a verification
gate for AI-generated code.**

The memory/assistant platform is **archived, not deleted**. The verification
tooling that was built as scaffolding *for* it is the product.

---

## Why — the evidence, not the vibe

On 2026-08-12 a full working session produced, measured on the live box:

| Measurement | Value |
|---|---|
| Writes to the brain substrate (lifetime, founder's tenant) | **34,041** (`add_link` 18,054 + `put_page` 15,987) |
| Semantic reads (`query` + `recall` + `search`, lifetime) | **8** |
| `/api/action/execute` calls in the router's entire 27-day log | **1** — and it 401'd |
| External users | 2 (founder's partner and uncle), both last active 2026-07-18 |
| Waitlist signups | 0 |
| Brain composition | ~69% commodity encyclopedia content (`max-heap`, `LDL`, `thread-pools`) |
| Founder-specific pages | ~3% |

The substrate was written 34,000 times and semantically read 8 times. The
retrieval path — the entire point of the product — has never been exercised.

**The corrected reading (important, the first analysis got this wrong):** this is
NOT evidence of market rejection. Two users who are family members is not a churn
signal; nobody was ever acquired. Nobody knows the product exists. The founder
built it as a prototype and was still building it. Framing months of building as
"avoidance of a test you could have run in a week" was wrong and insulting — you
cannot test-drive a car that is still a drawing.

**What the numbers actually show:** the thing is not yet good enough for its own
author to reach for, and there is no instrument telling anyone whether it works.
That is a prototype-stage finding, not a verdict on demand.

## What the founder is actually right about

The real thesis was never "AI memory is lossy." It is that **the tools you build
with thrash, forget, fabricate, and leave wreckage** — and Curia was built to fix
that. Every failure the assistant agent produced during the 2026-08-12 session is
not noise around the thesis; it IS the thesis.

Three sophisticated people with the exact need bounced off:
- Partner: believes in it, calls it **unstable**, stops processing at the word "AI"
- Uncle (tech-savvy, business-involved): "that's neat, it's like talking to my computer"
- Daniel: was told about Hermes by the founder, **installed it, uses it daily** —
  and will not try Curia, which is Hermes plus persistence. Then enthusiastically
  showed the founder Obsidian, which is what Curia's datastore was modeled on.

None said "I don't need this." All three said a version of "I don't understand
what this does for me." The pitch described **architecture** ("Hermes on my VPS in
a container that follows you everywhere") rather than outcome. And the honest
blocker underneath the messaging: it is unstable, and Daniel's Hermes works today.
No pitch survives "switch from a working thing to my broken thing."

**Being early is the real position.** Daniel has the exact pain right now — work
computer only, no phone, juggling degrading context windows — and does not
experience it as pain. He experiences it as how computers work. That is what early
looks like from the inside, and it is indistinguishable from being wrong until the
market arrives. Which means: if the thesis is right, the strategy is **survival at
low burn until the pain becomes legible**, not persuasion.

---

## What the new product is

**A gate, not an org.** An adversarial verifier that refuses to let AI-generated
changes through unverified.

The wedge is ONE role, not the whole pipeline: an agent pointed at **refuting** a
change, that proves its claims by running commands against the real running
system, returns `CONFIRMED` / `REFUTED` / `UNVERIFIED`, and **fails closed**.

### Why this and not the platform

- **The market pays.** Every team running Claude Code / Cursor / Copilot at scale
  is bleeding from confidently-wrong agent output. That is a budget line.
- **Distribution is a channel the founder already stands in.** Dev tool: GitHub,
  Show HN, the Claude Code community, later the VSC marketplace. No personality
  brand, no social grinding, no AUP to violate, no pigeonholing.
- **It is not early.** Nobody feels the pain of forgotten context yet (Daniel
  proved that). *Everyone* using agents feels confidently-wrong output today.
- **It is ~1,719 lines of Python + 354 lines of role definitions.** No
  multi-tenancy, no encryption, no connectors, no portal, no 26 containers.
- **Zero hardcoded platform paths in the engine** — verified; the coupling is all
  config. The extraction is small.
- **The founder didn't build it as a product** — it was scaffolding. That is
  usually the tell.

### The differentiator (this is the defensible part)

CodeRabbit, Greptile and friends **read the diff**. This verifier **runs commands
against the real system**: `docker exec`, DB queries, disposable git worktrees to
establish a baseline, constructed fixtures to prove a guard is not vacuous.

It answers *"did it actually work on the running system"*, not *"does this code
look correct."* Nobody ships that.

### The trap to never repeat

The archived platform contains **Paperclip** — a heavyweight agent-*org* (hire
agents, org charts, GUI config, budgets). It failed. Its own replacement's README
says it "fought a solo founder at every step."

**This product is a gate, not an org.** If it grows org features, it has become
Paperclip again and the failure repeats. Guard this boundary.

---

## The proof (this is also the marketing)

In one session on 2026-08-12, the verification loop caught **six** defects the
building agent was confident about. Each is a real, merged fix with commands and
diffs. These are the README case studies:

1. **`provision_user.sh:198`** — a `chown -R … || die` that hard-aborted
   provisioning for any tenant whose containers had ever started (Docker
   materializes bind-mount targets as root; a non-root run can never chown them).
   The identical bug had been fixed at the *other* call site 2026-07-17 and never
   applied here.
2. **The orphan reconciler wrote host paths** into a job field the consumer reads
   from *inside* a container, so every recovered file would have failed — while
   the CLI printed `"N/N enqueued as pending"`. Silent wrong-answer.
3. **`to=None` mounted a dead composer** — validation disabled the Send button,
   which meant the click handler never fired, so the error state never painted.
   A silently-mounted, permanently-inert surface.
4. **Two guard tests passed vacuously.** The reviewer reverted each fix and proved
   the tests actually failed — one of them by patching a refusal into a
   "looks-refused-but-isn't" fall-through.
5. **`HERMES_HTTP_URL` was never set**, so every per-user portal called *another
   tenant's* backend with its own credentials. Found by the founder's own Send
   returning 401. The prior "LIVE demo" had passed **by accident** because the dev
   account's token happened to match.
6. **`deploy_sidecars.sh` reported "every container running current source"** while
   deploying nothing — it watches five named entrypoints and not `connectors/`.
   A deploy tool whose blind spot reads as success.

**The through-line, and the invariant worth encoding:** *a fix isn't done until
the generator is dead and a guard asserts it stays dead.* Five of today's bugs
were fixes applied at one call site and not its sibling, with no test asserting
the shape stayed gone.

---

## Monetization

**Not MIT.** That was a reflexive default and it is wrong for this goal.

| Layer | License | Purpose |
|---|---|---|
| CLI (`curia review`) | Source-available, **free for individuals, commercial license required for company use** | Distribution — the thing that can't be bought |
| CI gate (blocks the merge, keeps the audit trail) | Paid, ~$20–50/seat/mo | Revenue |
| Hosted runners | Later, only if demanded | — |

**What actually defends revenue:** not the 2,628 lines (reimplementable in a
weekend) and not the prompts (they leak on first ship). It is the **enforcement
point**. A CLI someone runs voluntarily is a suggestion; a gate that blocks the
merge is a control, and controls are what companies buy. Teams shipping
agent-written code increasingly need the audit record for compliance, not just
quality.

$2k/mo ≈ 50 seats or ~10 small teams. Reachable for a dev tool solving a live,
expensive, universally-felt problem. Not reachable for a personal assistant with
two users who are family.

### The sequencing rule — do NOT violate this

**Ship the free CLI first. Post it once. Build nothing else until someone asks
"can this block our merges?"**

That question is the entire market research, and it pre-qualifies the asker as a
buyer. Building the CI gate before that is the platform mistake in a new costume.

---

## Naming

**Keep "Curia."** Retire "Foreman" as the product name.

- `foreman` is triple-collided in the exact target audience: PyPI `foreman` is
  taken (a client for The Foreman, Red Hat's infra tool), `theforeman.org` is a
  major project, and `ddollar/foreman` is the Ruby Procfile runner every developer
  has used. For a product whose only bottleneck is discovery, that is disqualifying.
- A *curia* is a deliberative body that hears arguments and renders a verdict.
  That fit the memory product loosely; it fits an adversarial verification gate
  exactly.
- `getcuria.ai` and `getcuria.app` are already owned with working DNS (cut over to
  Fastmail 2026-08-12), and people in the founder's orbit already associate the
  name with him.

---

## What happens to the old platform

**Archive the repo. Destroy everything else.** See [`TEARDOWN.md`](TEARDOWN.md)
for the ordered procedure — that document is authoritative on execution.

- **The repo** — archive on GitHub, do not delete. Git history is the record.
- **The running stack and the box** — **destroyed.** `curia-prod` is deleted, ~$100/mo
  recovered. There is no platform to keep containers running for.
- **The brain data** — **not preserved.** 4,344 pages: 2,989 commodity encyclopedia,
  310 `"User is asking about…"` placeholders, 748 stubs under 200 bytes. `people/`
  contains *Aristotle*; `goals/` contains a stranger's visa application. The Storage
  Box archives are `.age`-encrypted copies of the same junk. The library files were
  uploaded from the founder's own machine and he has the originals.
- **The secrets** — revoked, not archived.

> **Correction, recorded deliberately.** This section originally said "do NOT tear
> down 26 containers… the box costs the same either way" and "preserve the brain
> regardless of everything else." Both were wrong, and both were my recommendation,
> not the founder's decision. He overruled each with evidence — the box is a real
> $100/mo line item on a solo founder's burn, and the brain is junk by measurement.
> The wrong version is left visible rather than silently rewritten because this
> document's whole purpose is to stop an agent contradicting a recent decision using
> an older one. Anyone reading only the strikethrough gets the failure mode this
> file exists to prevent.

---

## Founder context an agent must not lose

- Solo. DFW. No team, no audience, no social following, no distribution network.
  Goal: a useful tool that earns real side income, ideally acquired for 5–6 figures,
  then repeat. **Loathes** audience-grinding on social platforms.
- Works almost entirely inside VS Code now; barely uses Claude Desktop or ChatGPT.
- Also maintains **silo** (`HLLMR/silo`) — an FS25 mod manager, Rust, MIT, signed,
  ~15 unique repo viewers in 14 days. **Explicitly NOT a monetization play** — it
  is portfolio, practice, and proof he can build. Do not pitch him on monetizing it.
- Previously closed a candy company (2024). This is not his first hard call.
- **Oryn is "it"** — never "she/her." This has been corrected many times.
- He has been burned repeatedly by confident agents that were wrong. Verify before
  asserting; say "I don't know"; never fabricate a quote or a record.

## Open questions

- Does the competitive read hold? The strategic analysis leaned on a claim about a
  large open-source sovereign-agent competitor that was **web-search only, never
  installed**. Verify before betting on it.
- What is the minimum `curia review` surface that works in someone else's repo
  without adopting the whole pipeline?
- Does the reviewer's power depend on operator-level system access (docker exec,
  DB)? If so, what is the safe sandboxed version for a customer's CI?
