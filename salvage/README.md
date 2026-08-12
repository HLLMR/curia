# salvage/ — a quarry, not a library

**Nothing in here is part of Curia.** It is not imported, not tested, not on the
package path, and not covered by CI. It is raw material pulled off `curia-prod`
before that host was destroyed, kept because the extraction window closes
permanently and the material is cheap to carry.

**The rule: nothing leaves this directory without being rewritten.** Copying a file
out of `salvage/` into `curia/` unexamined is how the archived platform's coupling
gets back in. Mine it for patterns; port deliberately; delete what you've used.

## What's here and why it was worth carrying

| File | Why |
|---|---|
| `scripts/smoke_tier1.sh` | 874 lines and the largest existing corpus of *empirical assertions against a running system* — the exact style the reviewer role uses in prose. This is the quarry for turning verify commands into config instead of prompt text, which is the next task. Its targets are platform-specific; its **shapes** are the asset. |
| `scripts/state_of_record.py` | Regenerates a live-state block **in place** rather than appending, with a fail-closed `--check` mode. Written because a status doc had accumulated 8 reverse-chronological banners. This is "don't leave doc debris" as executable code. |
| `scripts/adr_ledger_check.py` | Bidirectional fail-closed gate: every decision file has a ledger row, every row resolves to a file. Deliberately *checks* rather than regenerates, so human nuance survives. Generalizes to any repo with a decision log — including this one. |
| `scripts/ralph_check_regression.sh` | The "did it get worse" primitive: compare today's result to the last committed baseline, exit 1 on regression, 2 on missing, 3 on unparseable. Small, and already fail-closed. |
| `scripts/deploy_sidecars.sh` | **Kept as a fixture, not a tool.** This is README case study #6 — the deploy tool that printed *"every container is running current source"* while watching five named files and not the directory the fix was in. It is the regression fixture for whether the reviewer still catches that shape. Do not run it. |
| `docs/THESIS.md` | The anti-drift thesis the platform was built on. It survived the pivot better than the platform did — it is now roughly the product thesis. Also the dependency `editor.md` verified copy against, if the marketing track is ever restored. |
| `docs/foreman-fencing.md` | The security fencing model for the engine that was kept — the one archived doc that is about *this* code rather than the platform. |

## What was deliberately NOT carried

Recorded so it isn't re-litigated. All of it remains in the archived
`HLLMR/curia-app` git history, which is why not carrying it is safe:

- **The security docs** (`threat-model.md`, `client-ip-chain.md`,
  `autonomy-kill-switch.md`, `operator-data-access-lockdown.md`) — they describe a
  multi-tenant encrypted platform with a portal and a public edge. Curia is a local
  CLI. These are good documents about a thing that no longer exists.
- **`curia/keyd/`** (1,001 LOC envelope encryption), **`auth/`** (1,182 LOC),
  **`hermes/connectors/`** (~2,900 LOC, 7 providers), **`roz_chunker.py`** — real,
  working, and a different business. Folding any of them in is how a gate becomes a
  platform. If one of them is ever a product, it starts from the archived repo.
- **The other 9 role files** in `.claude/agents/` (security, backend/frontend lead,
  ux, strategist, copywriter, editor, publisher, architect). Reinstating them is
  precisely how a gate becomes an org again. See `CLAUDE.md`.
- **The brain** — the engine is upstream third-party (`garrytan/gbrain`, pinned
  `a55de712`), wrapped rather than forked per its own Dockerfile; Curia's total
  add was a ~11KB exporter and entrypoint. There was never anything to extract.
  The brain *data* was junk by measurement — see `TEARDOWN.md` §Non-goals.
