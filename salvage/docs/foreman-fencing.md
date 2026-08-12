# Foreman fencing — what's fenced, what isn't, what's staged

- **Status:** Living
- **Owner discipline:** security
- **Companions:** `tools/foreman/DESIGN.md` (the orchestrator), [`docs/THESIS.md`](../THESIS.md), ADR-033 (Oryn autonomy kill-switch — Foreman is *outside* it), `docs/security/spend-cap-spend1.md`

## The risk (Board Room, 2026-07-28)

Foreman spawns `claude -p` in `bypassPermissions` for the build/review/deploy
stages. Those runs execute **as `hllmr`** — operator, in the `docker` group,
root-equivalent on curia-prod — and are **outside Oryn's kill-switch** (ADR-033
governs *Oryn's* action surface, not a tool the operator runs). A live tick can
run commands and spend budget **unattended** the moment a systemd timer fires.
That is the single largest new risk the Foreman work introduced, and it is the
one to close before any unattended autonomy.

## Fenced now (shipped 2026-07-28, branch `drift/entry-point-and-gates`)

1. **Autonomy freeze, default ON (the arm-gate).** A *live* tick is refused
   unless explicitly armed — `foreman arm` (persistent `.foreman/ARMED`) or
   `FOREMAN_ARMED=1` (one invocation). Independent of the per-stage approval
   gate: approval stops *consequential* work; the arm-gate stops *all* live
   execution. A firing timer while disarmed does nothing. `pipeline.is_armed()`,
   enforced in `cli.cmd_tick`'s live path, `rc=3` when frozen. Dry-run is always
   allowed (mutates nothing).
2. **Secrets out of the child process env.** `runner.sanitized_env()` strips
   secret-shaped keys (`*SECRET*`, `*TOKEN*`, `*PASSWORD*`, `*API_KEY*`, `HMAC`,
   `OPENROUTER`, `COHERE`, `RESEND`, `POSTGRES`, `PRIVATE_KEY`, `CREDENTIAL`)
   from the environment a spawned run inherits, so a run cannot exfiltrate
   account secrets by echoing its environment.
3. **Scheduled path defaults to dry.** `foreman-tick-cron.sh` `FOREMAN_TICK_MODE`
   now defaults to `dry` (was `live`). Two independent safeties (dry-default +
   arm-gate) stand between a firing timer and an unattended live run.
4. **The dev-brain bridge is read-only** (`scripts/devbrain_bridge_serve.sh`,
   forced-command key, read-only DB role `oryn_user_0_ro`) — a Foreman run reads
   Oryn-0 but cannot write it.

## NOT fenced yet (honest residual)

- **Filesystem reach.** A `bypassPermissions` run can still *read* `/srv/curia/secrets/.env`
  and any tenant's brain from disk directly — the env fence does not stop disk
  reads. This is the real sandbox and it is **not** built. Until it is, **live
  Foreman is trusted-operator-only and must not run unattended against anything
  it shouldn't be able to read.**
- **Write blast radius.** Build-stage runs write within a per-task git worktree,
  but that worktree is on the same host FS; nothing technically confines writes
  to it beyond the discard-and-flag discipline for non-writing stages.

## Staged (before unattended autonomy is enabled)

1. **Real FS confinement of live runs** — run the spawned `claude` under a
   restricted view that cannot read `/srv/curia/secrets` or `/srv/curia/users/*`
   (bwrap/namespace, dedicated low-priv uid, or a container). Design owed.
2. **SPEND-1** (`docs/security/spend-cap-spend1.md`) — per-user OpenRouter spend
   cap; a live-autonomy budget is not a substitute for the account-level cap.
3. **Bring Foreman under an operator kill-switch** analogous to ADR-033 — a
   single authoritative "freeze all autonomy" the disarm already approximates.

Sequence: arm-gate + env fence + dry-default (done) → FS confinement + SPEND-1
(staged) → only then consider enabling the timer. Do not enable unattended live
autonomy while the FS residual is open.
