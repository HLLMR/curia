# Curia platform teardown — Point A → Point B

**Written 2026-08-12.** Companion to [`DECISIONS.md`](DECISIONS.md), which explains
*why*. This document is the *how*, in order, with a verification gate at every step.

**If you are an agent reading this cold:** follow the phases in order. Do not
improvise, do not reorder, do not "helpfully" preserve things — every preservation
instinct was already tested and rejected below (§Non-goals). Steps marked
**[FOUNDER]** are not yours to execute.

---

## Point A — verified current state (2026-08-12)

| | |
|---|---|
| Host | `curia-prod`, Hetzner CCX23, ~$100/mo |
| Running | 26 containers, 5 tenants (0=dev, 1=founder, 2/3=external, 99=test) |
| External users | 2, both last active **2026-07-18** (25 days dormant) |
| Data | **Nothing unique.** Brain is 69% encyclopedia junk; library files are copies of local originals; the one email-sourced PDF is still in Fastmail |
| Storage Box | `u595146` — **SHARED with hllmr-dev.** Only `/home/curia-prod` is Curia's |
| Domains | `getcuria.ai`, `getcuria.app`, `getoryn.ai`, `getoryn.app` — all on Fastmail DNS, all A-records → `5.78.184.201` |
| Credentials | 41 secrets in `/srv/curia/secrets/.env`; ~11 are externally-revocable |
| Product code | Verification engine (1,719 LOC) — **extracted**, see `HLLMR/Curia` |

## Point B — target state

- `curia-prod` destroyed; ~$100/mo recovered
- Storage Box retained, `/home/curia-prod` cleared, `hllmr-dev` unaffected
- All external API credentials revoked
- Domains resolving somewhere that isn't a dead IP
- Curia = a local verification CLI in `~/curia`, no server, no containers

## Non-goals — already considered and rejected

Do not reopen these. Each was proposed and killed with evidence:

- ❌ **Archiving the brain.** 4,344 pages: 2,989 encyclopedia (`max-heap`, `LDL`),
  310 "User is asking about…" placeholders, 748 stubs <200 bytes. `people/`
  contains *Aristotle*. `goals/` contains a stranger's visa application. Junk.
- ❌ **Keeping Storage Box archives.** They are `.age`-encrypted copies of the junk brain.
- ❌ **Copying the library.** Uploaded from the founder's own machine; he has the originals.
- ❌ **Preserving `.env` secrets.** They are Curia-specific. Revoke, don't archive.
- ⚠️ **Vault key** (`/root/.curia-vault-key`, 184 bytes) — optional. Free to park in a
  password manager as insurance; genuinely not required. Founder's call, asked once, dropped.

---

## Phase 0 — Extract the product (BEFORE anything else)

The verification engine is the entire reason for the pivot. Get it out first.

- [x] Extract `tools/foreman` + the 4 code-track role files + `SOUL.md` into `~/curia`.
      **Copied, not `subtree split` — platform git history was NOT carried.** It
      remains in the archived `HLLMR/curia-app`; that was judged sufficient
- [x] **[FOUNDER]** create the GitHub remote and push — `HLLMR/Curia`, pushed 2026-08-12
- [x] Verify: `~/curia` builds and `pytest` passes (91 tests) **with `/opt/curia` unmounted from `$PATH`** —
      proves zero residual coupling

**Gate:** do not proceed until the engine runs from `~/curia` on a machine that is not
`curia-prod`. Everything after this is destructive.

## Phase 1 — Stop the bleeding (reversible, do today)

- [x] Disable cost-incurring crons in `/etc/cron.d/curia-monitor`: Watson ×2 daily,
      `gbrain_dream_nightly`, `git_feed_to_devbrain` (hourly), `giles_top_ten_rebuild`,
      `openrouter_credit_monitor`
- [x] Disable systemd timers: `curia-prism-corpus`, `curia-smoke-tier1`,
      `curia-traffic-monitor`, `curia-alert-dispatch`, `curia-traffic-digest`
- [x] Verify: `systemctl list-timers | grep curia` → empty; `crontab -l` and
      `/etc/cron.d/curia-monitor` → no active Curia jobs

**Effect:** OpenRouter spend stops immediately. Containers keep running. Fully reversible.

## Phase 2 — Revoke external credentials **[FOUNDER]**

Only these leave the box and must be killed in vendor consoles. Everything else
(DB passwords, per-user web/gbrain tokens, KEYD unwrap tokens, HMAC secrets) dies
with the host and needs no action.

| Credential | Where to revoke |
|---|---|
| `OPENROUTER_API_KEY` + 5× `HERMES_USER{0,1,2,3,99}_OPENROUTER_API_KEY` | openrouter.ai — keys page |
| `RESEND_API_KEY` | resend.com |
| `COHERE_API_KEY` | dashboard.cohere.com |
| `BRAVE_API_KEY` | brave.com/search/api |
| `OPENAI_API_KEY` | platform.openai.com |
| `GOOGLE_DRIVE_CLIENT_SECRET` | Google Cloud console — OAuth client |
| Fastmail JMAP token (`/srv/curia/users/1/hermes/roz-secrets/`) | Fastmail → app passwords |
| `github-deploy.ed25519`, `github-curia-brain.ed25519` | GitHub → repo deploy keys |
| `storagebox.ed25519` | **Keep** if hllmr-dev uses it — verify first |

- [ ] Verify: an OpenRouter call from the box returns 401

> ⚠️ `storagebox.ed25519` may be the same key hllmr-dev authenticates with.
> **Check hllmr-dev before revoking it** or you lock yourself out of the Storage Box.

## Phase 3 — Relink Storage Box **[FOUNDER]**

Storage Box `u595146` is shared. Contents:

```
/home/curia-prod    ← Curia's. Delete.
/home/hllmr-dev     ← KEEP
/home/vaults        ← CHECK before touching (may contain hllmr-dev vaults)
/home/cold-storage  ← CHECK — may be personal, not Curia
/home/cold-vault    ← CHECK
```

- [ ] Confirm hllmr-dev can still authenticate independently
- [ ] Inspect `/home/vaults`, `/home/cold-storage`, `/home/cold-vault` — **do not
      delete anything not confirmed Curia-only**
- [ ] Delete `/home/curia-prod` only
- [ ] Verify: hllmr-dev backup run succeeds after the change

## Phase 4 — Domains **[FOUNDER]**

All four A-records point at `5.78.184.201`. When the box dies they resolve to nothing.

- [ ] `getcuria.ai` — **keeping this name for the product.** Point at GitHub Pages,
      a static host, or a parked page. Do NOT leave it pointing at a dead IP.
- [ ] `getcuria.app`, `getoryn.app` — currently 301-redirect via NPM *on the box*.
      Those redirects die. Re-point or park.
- [ ] `getoryn.ai` — decide: park or release at renewal
- [ ] Leave **MX / SPF / DKIM / DMARC untouched** — mail is on Fastmail and is
      independent of the VPS. `security@` and `hello@getcuria.ai` keep working.
- [ ] Verify: no A-record for any of the four still resolves to `5.78.184.201`

## Phase 5 — Destroy **[FOUNDER]** — IRREVERSIBLE

- [ ] Optional: `hcloud server create-image` snapshot as a 30-day undo (~$1/mo)
- [ ] `hcloud server delete curia-prod`
- [ ] Detach/delete the LUKS volume
- [ ] Verify: Hetzner console shows no curia-prod server or volume; next invoice drops

> **This session is SSH'd into `curia-prod`.** When it dies, this workspace dies with
> it. Move to a local checkout of `~/curia` before executing this phase.

---

## Rollback points

| After | Still reversible? |
|---|---|
| Phase 0 | Yes — nothing changed on the box |
| Phase 1 | Yes — re-enable crons |
| Phase 2 | Partly — keys must be re-issued, not un-revoked |
| Phase 3 | No — deleted archives are gone |
| Phase 4 | Yes — DNS is just records |
| Phase 5 | **No.** Snapshot first if unsure. |

## Post-teardown

- [ ] Archive `HLLMR/curia-app` on GitHub (do not delete — history is the record)
- [ ] Confirm the next Hetzner invoice reflects the drop
- [ ] `DECISIONS.md` becomes the seed doc for the new repo's README work
