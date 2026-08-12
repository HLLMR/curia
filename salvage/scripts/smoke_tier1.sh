#!/usr/bin/env bash
# scripts/smoke_tier1.sh — Curia/Oryn Tier 1 smoke harness.
#
# READ-ONLY invariant checks, safe to run against ALL provisioned users
# INCLUDING user-1 (the founder's real account) — nothing here writes,
# resets, or tears down anything. Meant to run frequently (systemd timer,
# see scripts/systemd/curia-smoke-tier1.timer) and to be run by hand.
#
# Full design rationale + bug-to-check mapping: docs/ops/smoke-harness.md
#
# Exit codes (matches scripts/backup_health_monitor.sh convention):
#   0 = all checks PASS
#   1 = at least one WARN, no CRIT
#   2 = at least one CRIT (something is actually broken)
#   3 = harness/script error (couldn't even run the checks)
#
# Usage:
#   scripts/smoke_tier1.sh                  # run all checks, write report
#   scripts/smoke_tier1.sh --no-report       # print to stderr only (dev use)

set -uo pipefail   # deliberately NOT -e — see tests/smoke/lib.sh header

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/.." && pwd)"
# shellcheck source=../tests/smoke/lib.sh
source "$REPO_ROOT/tests/smoke/lib.sh"

REPORTS_DIR=/srv/curia/monitor/reports/smoke-tier1
ALERTS_DIR=/srv/curia/monitor/alerts
WRITE_REPORT=1
MIRROR_LAG_WARN_SECS=120   # 4x the 30s export cycle
PAGES_STATE_DIR=/srv/curia/monitor/state/smoke-tier1
ROZ_STUCK_QUEUE_WARN_SECS="${ROZ_STUCK_QUEUE_WARN_SECS:-300}"       # 5min — drain
                                    # loop polls every ~2s; this much pending age
                                    # with drain_task_alive=true is stuck.
                                    # Env-overridable for manual verification.
WATSON_STUCK_QUEUE_WARN_SECS="${WATSON_STUCK_QUEUE_WARN_SECS:-97200}" # 27h —
                                    # nightly cadence (24h) + slack, so a normal
                                    # between-cycles wait never CRITs.
                                    # Env-overridable for manual verification.
# Users deliberately excluded from Watson's nightly drain (dev-brains etc.).
# MUST mirror watson_run_nightly.sh's WATSON_EXCLUDE_UIDS default (also "0"), or
# an excluded user's forever-pending queue will false-CRIT here. Kept as a
# separate copy rather than a shared file for now; if these two ever drift, an
# excluded user reads as "stuck" — see check_staff_productivity_watson.
WATSON_EXCLUDE_UIDS="${WATSON_EXCLUDE_UIDS:-0}"

for a in "$@"; do
  case "$a" in
    --no-report) WRITE_REPORT=0 ;;
    *) echo "unknown arg: $a" >&2; exit 3 ;;
  esac
done

# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------
if ! docker inspect curia-postgres >/dev/null 2>&1; then
  smoke_record "$SMOKE_SEV_ERROR" preflight "curia-postgres is not running — cannot run any check"
  exit 3
fi

USER_IDS="$(smoke_discover_user_ids)"
if [ -z "$USER_IDS" ]; then
  smoke_record "$SMOKE_SEV_ERROR" preflight "no hermes-user-* containers found running"
  exit 3
fi

VANTAGE="$(smoke_vantage_container)" || {
  smoke_record "$SMOKE_SEV_ERROR" preflight "no vantage container (oryn-portal-public/user-0/user-1) is running — cannot run router/portal checks"
  VANTAGE=""
}
if [ -n "$VANTAGE" ]; then
  if ! smoke_http_init "$VANTAGE"; then
    smoke_record "$SMOKE_SEV_ERROR" preflight "docker cp of http_probe.mjs into $VANTAGE failed"
    VANTAGE=""
  fi
fi
cleanup() { [ -n "$VANTAGE" ] && smoke_http_cleanup "$VANTAGE"; }
trap cleanup EXIT

echo "=== Curia smoke Tier 1 — $(smoke_now_iso) — users: $(echo "$USER_IDS" | tr '\n' ' ')" >&2

# ---------------------------------------------------------------------------
# Check 1 — sidecar healthz honesty, per user
#
# Catches: bug#4 (healthz that returned ok:True unconditionally) and, via
# the independent DB cross-check, bug#2 (sources=0 killing brain writes
# silently) a second, sidecar-restart-independent way.
# ---------------------------------------------------------------------------
check_sidecar_healthz() {
  local uid="$1"
  local hermes="hermes-user-$uid"
  local port json status

  for port in 4444 4445 4446 4447 4448; do
    if ! json="$(docker exec "$hermes" curl -sS --max-time 5 -w '\n%{http_code}' "http://127.0.0.1:$port/healthz" 2>&1)"; then
      smoke_record "$SMOKE_SEV_CRIT" "healthz.user$uid.$port" "unreachable: $json"
      continue
    fi
    status="$(echo "$json" | tail -1)"
    body="$(echo "$json" | sed '$d')"

    if [ "$port" = 4445 ]; then
      # PRISM / MCP proxy — this is the one with the real brain-source
      # probe (mcp_proxy_sidecar.py::_probe_brain_source, the G-fix that
      # replaced a hardcoded ok:True). A 503 here is CORRECT reporting of
      # a real problem, not a harness failure — treat 503-with-parseable-
      # error-body as informative, not "unreachable".
      brain_source="$(echo "$body" | smoke_json_field brain_source)"
      if [ "$status" != "200" ] && [ "$status" != "503" ]; then
        smoke_record "$SMOKE_SEV_CRIT" "healthz.user$uid.4445" "unexpected HTTP $status: $body"
      elif [ "$brain_source" != "True" ] && [ "$brain_source" != "true" ]; then
        local err; err="$(echo "$body" | smoke_json_field brain_error)"
        smoke_record "$SMOKE_SEV_CRIT" "healthz.user$uid.4445" "brain_source=false (HTTP $status) — $err"
      else
        smoke_record "$SMOKE_SEV_OK" "healthz.user$uid.4445" "brain_source=true"
      fi
    elif [ "$port" = 4446 ]; then
      db="$(echo "$body" | smoke_json_field db)"
      if [ "$status" != "200" ] && [ "$status" != "503" ]; then
        smoke_record "$SMOKE_SEV_CRIT" "healthz.user$uid.4446" "unexpected HTTP $status: $body"
      elif [ "$db" != "True" ] && [ "$db" != "true" ]; then
        local err; err="$(echo "$body" | smoke_json_field db_error)"
        smoke_record "$SMOKE_SEV_CRIT" "healthz.user$uid.4446" "db probe failed (HTTP $status) — $err"
      else
        smoke_record "$SMOKE_SEV_OK" "healthz.user$uid.4446" "db=true"
      fi
    else
      # 4444 (Oryn gateway), 4447 (Watson), 4448 (Roz) — liveness-only by
      # documented design (see docs/backend/roz-architecture.md +
      # watson-architecture.md). We still fail loud on unreachable/non-200/
      # unparseable-JSON — a liveness probe that can't even do THAT is
      # exactly the "looks healthy, is dead" lie this harness exists to
      # catch — we just don't demand a dependency probe these endpoints
      # were never designed to run.
      if [ "$status" != "200" ]; then
        smoke_record "$SMOKE_SEV_CRIT" "healthz.user$uid.$port" "HTTP $status: $body"
      elif ! echo "$body" | python3 -c 'import json,sys; json.load(sys.stdin)' 2>/dev/null; then
        smoke_record "$SMOKE_SEV_CRIT" "healthz.user$uid.$port" "200 but body is not valid JSON: $body"
      else
        smoke_record "$SMOKE_SEV_OK" "healthz.user$uid.$port" "200, liveness OK"
      fi
    fi
  done
}

# ---------------------------------------------------------------------------
# Check 2 — brain write precondition + pages monotonicity, per user (direct
# SQL, independent of any sidecar's self-report).
#
# Catches: bug#2 (sources=0 killing all brain writes silently) even if
# every sidecar was restarted just before the run and its healthz cache is
# fresh — this hits Postgres directly, no shared code path with check 1.
# ---------------------------------------------------------------------------
check_brain_write_precondition() {
  local uid="$1"
  local db="oryn_user_$uid"
  local sources pages

  if ! sources="$(smoke_psql_ro "$db" "SELECT count(*) FROM sources WHERE name = 'default';")"; then
    smoke_record "$SMOKE_SEV_CRIT" "brain_precondition.user$uid" "sources query FAILED (DB unreachable or schema broken)"
    return
  fi
  sources="$(echo "$sources" | tr -d '[:space:]')"
  if [ "$sources" = "0" ]; then
    smoke_record "$SMOKE_SEV_CRIT" "brain_precondition.user$uid" \
      "gbrain 'default' source MISSING (count=0) — every put_page will FK-fail. Re-seed: docs/ops/wipe-and-rebuild.md CURA-45 step"
  else
    smoke_record "$SMOKE_SEV_OK" "brain_precondition.user$uid" "sources(default)=$sources"
  fi

  if ! pages="$(smoke_psql_ro "$db" "SELECT count(*) FROM pages WHERE deleted_at IS NULL;")"; then
    smoke_record "$SMOKE_SEV_CRIT" "pages_count.user$uid" "pages query FAILED"
    return
  fi
  pages="$(echo "$pages" | tr -d '[:space:]')"

  install -d -m 700 -o hllmr -g hllmr "$PAGES_STATE_DIR" 2>/dev/null || install -d -m 700 "$PAGES_STATE_DIR"
  local state_file="$PAGES_STATE_DIR/user_${uid}.count"
  local prev=""
  [ -f "$state_file" ] && prev="$(cat "$state_file")"
  if [ -n "$prev" ] && [ "$pages" -lt "$prev" ]; then
    smoke_record "$SMOKE_SEV_CRIT" "pages_count.user$uid" \
      "pages count REGRESSED: $prev -> $pages (pages should be monotonic; a drop means data loss, not just 'no growth')"
  else
    smoke_record "$SMOKE_SEV_OK" "pages_count.user$uid" "pages=$pages (previous=$prev)"
  fi
  echo "$pages" > "$state_file"
}

# ---------------------------------------------------------------------------
# Check 3 — brain_exporter alive + markdown mirror not drifting, per user.
#
# Catches: a silent-mirror-death class of bug (not one of the six named
# bugs directly, but the same "reports healthy, isn't" shape — the mirror
# is exactly the thing ADR-024/029 exist for, and nothing else checks it).
# ---------------------------------------------------------------------------
check_mirror_health() {
  local uid="$1"
  local gbrain="gbrain-user-$uid"
  local db="oryn_user_$uid"

  if ! smoke_container_running "$gbrain"; then
    smoke_record "$SMOKE_SEV_CRIT" "exporter_alive.user$uid" "$gbrain is not running"
    return
  fi
  local cmdlines
  cmdlines="$(smoke_proc_cmdlines "$gbrain")" || {
    smoke_record "$SMOKE_SEV_CRIT" "exporter_alive.user$uid" "could not read /proc inside $gbrain"
    return
  }
  if echo "$cmdlines" | grep -q 'brain_exporter.sh'; then
    smoke_record "$SMOKE_SEV_OK" "exporter_alive.user$uid" "brain_exporter.sh process present"
  else
    smoke_record "$SMOKE_SEV_CRIT" "exporter_alive.user$uid" "brain_exporter.sh NOT found in $gbrain's process list — markdown mirror is dead"
  fi

  local brain_dir="/srv/curia/users/$uid/brain"
  if [ ! -d "$brain_dir/.git" ]; then
    smoke_record "$SMOKE_SEV_WARN" "mirror_lag.user$uid" "no git repo at $brain_dir — cannot check mirror lag"
    return
  fi
  local last_commit_epoch last_page_epoch
  last_commit_epoch="$(git -C "$brain_dir" log -1 --format=%ct 2>/dev/null)"
  local last_page_iso
  # trim only leading/trailing whitespace — the internal space between date
  # and time is load-bearing for `date -d` (tr -d '[:space:]' would eat it
  # too and silently produce an unparseable string).
  last_page_iso="$(smoke_psql_ro "$db" "SELECT max(updated_at) FROM pages;" 2>/dev/null | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')"
  if [ -z "$last_page_iso" ] || [ "$last_page_iso" = "" ]; then
    smoke_record "$SMOKE_SEV_OK" "mirror_lag.user$uid" "no pages yet — nothing to lag behind"
    return
  fi
  last_page_epoch="$(smoke_epoch_of_iso "$last_page_iso" 2>/dev/null)" || {
    smoke_record "$SMOKE_SEV_WARN" "mirror_lag.user$uid" "could not parse pages.updated_at='$last_page_iso'"
    return
  }
  if [ -z "$last_commit_epoch" ]; then
    smoke_record "$SMOKE_SEV_WARN" "mirror_lag.user$uid" "brain repo has no commits but pages exist (updated_at=$last_page_iso)"
    return
  fi
  local lag=$(( last_page_epoch - last_commit_epoch ))
  if [ "$lag" -gt "$MIRROR_LAG_WARN_SECS" ]; then
    smoke_record "$SMOKE_SEV_WARN" "mirror_lag.user$uid" \
      "latest page write is ${lag}s ahead of the latest export commit (>${MIRROR_LAG_WARN_SECS}s threshold) — mirror may be stuck"
  else
    smoke_record "$SMOKE_SEV_OK" "mirror_lag.user$uid" "mirror caught up (lag=${lag}s)"
  fi
}

# ---------------------------------------------------------------------------
# Check 4 — deploy-vs-source drift: bind-mounted hermes sidecars.
#
# Catches: bug#5 (containers running source months older than HEAD) for the
# bind-mounted case. Bind mounts mean the FILE on disk is always current —
# the drift is that the already-running PYTHON PROCESS loaded the old bytes
# at start and is not hot-reloaded.
#
# 2026-07-31 — REWRITTEN for PDR-008b (board/TASK-0012, board/TASK-0048). The
# StartedAt/baseline heuristic this replaced could only ever assert
# "something on disk changed since I last looked" — an indirect, stateful
# guess (git-blame this block if you need the old mechanism's reasoning).
# PDR-008a closes the gap at the source: each sidecar now hashes the files it
# ACTUALLY loaded, once, at main() start, and reports it as
# source.{md5,files} on its own /healthz (see hermes/{mcp_proxy_sidecar,
# giles,watson,roz}.py::_compute_source_fingerprint). This check just
# recomputes that SAME algorithm against the files currently on host disk and
# compares — direct proof, per sidecar, every run, no local state to go stale.
#
# ALGORITHM (must stay byte-identical to the in-process hasher — see the
# "ALGORITHM" note on board/TASK-0012): md5() over sorted(files); each
# update() is relpath.encode("utf-8") + b"\0" + the file's bytes. files are
# reported relative to /opt/data, which is $REPO_ROOT/hermes on the host
# (that's what's bind-mounted there).
#
# Fail-loud, per board/TASK-0012/0048: unreachable, non-200-without-a-
# source-field, unparseable JSON, a missing source.md5, or a sidecar-reported
# source.error are ALL "could not verify" CRITs — never a silent PASS. (A 503
# with a valid source.md5 is still checkable: PRISM's 503-on-brain-probe and
# its source fingerprint are independent facts — see check_sidecar_healthz.)
# Only a byte-identical host recompute earns PASS.
# ---------------------------------------------------------------------------
check_sidecar_source_drift() {
  local uid="$1"
  local hermes="hermes-user-$uid"
  local port json status body result outcome

  for port in 4445 4446 4447 4448; do
    if ! json="$(smoke_healthz_raw "$hermes" "$port")"; then
      smoke_record "$SMOKE_SEV_CRIT" "sidecar_drift.user$uid.$port" \
        "could not verify — sidecar did not report a source fingerprint: unreachable ($json)"
      continue
    fi
    status="$(echo "$json" | tail -1)"
    body="$(echo "$json" | sed '$d')"

    # smoke_json_field is scalar-only and can't hand back source.files (a
    # list), so this is one small python3 block (mirrors the inline JSON
    # parse at check_sidecar_healthz's liveness-only branch above): parse
    # source.{md5,files,error}, then recompute the 008a algorithm against
    # $REPO_ROOT/hermes and report a verdict. Never raises past this block —
    # any exception is caught and reported as "can't verify", matching the
    # fail-loud contract (a crashed comparator must not read as a PASS).
    result="$(echo "$body" | python3 -c '
import hashlib, json, sys

hermes_dir = sys.argv[1]
try:
    doc = json.load(sys.stdin)
except Exception as exc:
    print(f"UNPARSEABLE\t{exc}")
    sys.exit(0)

src = doc.get("source") if isinstance(doc, dict) else None
if not isinstance(src, dict):
    print("NO_SOURCE\tno source field in healthz body")
    sys.exit(0)
if "error" in src:
    print("SOURCE_ERROR\t" + str(src["error"]))
    sys.exit(0)
md5_reported = src.get("md5")
files = src.get("files")
if not md5_reported or not isinstance(files, list) or not files:
    print("NO_SOURCE\tsource.md5 or source.files absent/malformed")
    sys.exit(0)

h = hashlib.md5()
try:
    for relpath in sorted(files):
        with open(f"{hermes_dir}/{relpath}", "rb") as fh:
            h.update(relpath.encode("utf-8"))
            h.update(b"\0")
            h.update(fh.read())
except Exception as exc:
    print(f"HOST_READ_ERROR\t{exc}")
    sys.exit(0)

host_md5 = h.hexdigest()
files_csv = ",".join(sorted(files))
if host_md5 == md5_reported:
    print(f"MATCH\t{host_md5}\t{files_csv}")
else:
    print(f"MISMATCH\t{md5_reported}\t{host_md5}\t{files_csv}")
' "$REPO_ROOT/hermes")"

    outcome="${result%%$'\t'*}"
    case "$outcome" in
      MATCH)
        local matched_md5; matched_md5="${result#*$'\t'}"; matched_md5="${matched_md5%%$'\t'*}"
        smoke_record "$SMOKE_SEV_OK" "sidecar_drift.user$uid.$port" \
          "source fingerprint matches on-disk bytes (md5=$matched_md5, HTTP $status)"
        ;;
      MISMATCH)
        local reported host files_csv
        IFS=$'\t' read -r _ reported host files_csv <<< "$result"
        smoke_record "$SMOKE_SEV_CRIT" "sidecar_drift.user$uid.$port" \
          "$hermes is running STALE in-memory source on :$port — reported md5=$reported (what the process loaded) != host md5=$host (current on-disk bytes). Files: $files_csv. Fix: docker restart $hermes (or scripts/deploy_sidecars.sh --user $uid)."
        ;;
      NO_SOURCE|SOURCE_ERROR|UNPARSEABLE|HOST_READ_ERROR)
        local detail; detail="${result#*$'\t'}"
        smoke_record "$SMOKE_SEV_CRIT" "sidecar_drift.user$uid.$port" \
          "could not verify — sidecar did not report a source fingerprint: $detail (HTTP $status)"
        ;;
      *)
        smoke_record "$SMOKE_SEV_CRIT" "sidecar_drift.user$uid.$port" \
          "could not verify — sidecar did not report a source fingerprint: unrecognized comparator output '$result' (HTTP $status)"
        ;;
    esac
  done
}

# ---------------------------------------------------------------------------
# Check 5 — cross-tenant image consistency (hermes base image, gbrain
# image, portal image). Catches bug#5's other shape: a container built
# from an OLDER image than its siblings (the historical
# oryn-portal-user-1 == untagged 041fa728 vs current f5f52a90 incident,
# and the current hermes-user-1 == hermes-agent-deps:2026-07-18 vs
# hermes-user-0 == hermes-agent:v2026.5.16 generation split).
# ---------------------------------------------------------------------------
check_image_consistency() {
  local kind="$1"; shift
  local -a names=("$@")
  local -A images=()
  local n img
  for n in "${names[@]}"; do
    smoke_container_running "$n" || continue
    img="$(smoke_container_image_id "$n")"
    images["$n"]="$img"
  done
  if [ "${#images[@]}" -lt 2 ]; then
    smoke_record "$SMOKE_SEV_OK" "image_consistency.$kind" "fewer than 2 running containers of this kind — nothing to compare"
    return
  fi
  local first="" mismatch=0 detail=""
  for n in "${!images[@]}"; do
    if [ -z "$first" ]; then
      first="${images[$n]}"
    elif [ "${images[$n]}" != "$first" ]; then
      mismatch=1
    fi
    detail="$detail $n=${images[$n]:0:19}"
  done
  if [ "$mismatch" = 1 ]; then
    smoke_record "$SMOKE_SEV_CRIT" "image_consistency.$kind" "containers of the same kind are running DIFFERENT images:$detail"
  else
    smoke_record "$SMOKE_SEV_OK" "image_consistency.$kind" "all consistent:$detail"
  fi
}

# ---------------------------------------------------------------------------
# Check 6 — portal /brain + /healthz through the router with a valid authed
# session, per user. Catches bug#1 (/brain SSR-500) live, through the real
# front door (not a direct container hit that would bypass the XFF/session
# plumbing the router provides).
# ---------------------------------------------------------------------------
check_portal_authed_routes() {
  local uid="$1"
  [ -n "$VANTAGE" ] || { smoke_record "$SMOKE_SEV_ERROR" "portal_routes.user$uid" "no vantage container available"; return; }

  local email
  email="$(smoke_psql_ro postgres "SELECT email FROM accounts WHERE user_id = $uid;" 2>/dev/null | tr -d '[:space:]')"
  if [ -z "$email" ]; then
    smoke_record "$SMOKE_SEV_WARN" "portal_routes.user$uid" "no accounts row for this user yet (never onboarded) — skipping authed routing check"
    return
  fi

  local secret token
  secret="$(smoke_get_secret MAGIC_LINK_HMAC_SECRET)" || { smoke_record "$SMOKE_SEV_ERROR" "portal_routes.user$uid" "could not read MAGIC_LINK_HMAC_SECRET"; return; }
  token="$(MAGIC_LINK_HMAC_SECRET="$secret" python3 "$REPO_ROOT/tests/smoke/session_token.py" mint --email "$email" --purpose session)" || {
    smoke_record "$SMOKE_SEV_ERROR" "portal_routes.user$uid" "session_token.py mint failed"
    return
  }

  local path status resp router_dest
  # 2026-08-03: `/brain` REMOVED from this list. The route was deliberately
  # archived per the Beta_v2 plan (docs/in-flight/beta-v2/00-plan.md "ARCHIVE
  # now") and its source deleted in 139e906 (PDR-011a). The running portal image
  # predated that deletion, so it kept serving /brain and this check kept
  # passing; the 2026-08-03 image rebuild shipped the deletion and turned this
  # into a permanent CRIT on every recreated tenant. The 404 is CORRECT — the
  # assertion was stale. `/` is the authed landing route and is the right
  # substitute: it still proves the router resolves a session to the right
  # per-user portal, which is what this check exists for.
  for path in / /healthz; do
    if ! resp="$(smoke_http "$VANTAGE" GET "http://curia-router:8080$path" \
        --header "X-Forwarded-For: 198.51.100.1" --cookie "oryn_session=$token" --no-redirect)"; then
      smoke_record "$SMOKE_SEV_CRIT" "portal_routes.user$uid.$path" "transport failure hitting router: $resp"
      continue
    fi
    status="$(echo "$resp" | smoke_json_field status)"
    if [ "$status" != "200" ]; then
      local body_head; body_head="$(echo "$resp" | smoke_json_field body | head -c 300)"
      smoke_record "$SMOKE_SEV_CRIT" "portal_routes.user$uid.$path" "HTTP $status via router (expected 200) — $body_head"
      continue
    fi
    smoke_record "$SMOKE_SEV_OK" "portal_routes.user$uid.$path" "200 via router"
  done

  # Confirm the router actually sent this authed request to THIS user's OWN
  # portal — a 200 alone doesn't prove correct tenant isolation, a
  # misrouted-but-lucky 200 would pass a status-only check.
  router_dest="$(docker logs curia-router --since 15s 2>&1 | grep "GET /healthz -> " | tail -1)"
  if echo "$router_dest" | grep -q "oryn-portal-user-$uid (authed=True)"; then
    smoke_record "$SMOKE_SEV_OK" "portal_routes.user$uid.routing_target" "router log confirms -> oryn-portal-user-$uid"
  else
    smoke_record "$SMOKE_SEV_CRIT" "portal_routes.user$uid.routing_target" \
      "router log does NOT show authed route to oryn-portal-user-$uid (saw: '${router_dest:-<nothing in last 15s>}') — possible cross-tenant misroute"
  fi
}

# ---------------------------------------------------------------------------
# Check 7 — router public/anon path + the auth-pool regression class
# (bug#6: "auth pool that dialed 127.0.0.1"). An anonymous GET of a
# private-looking path must bounce to the front door; a GET with an
# invalid continuation token against the PUBLIC portal (the one most
# exposed to this exact bug, per docs/ops/system-state-of-record.md §3)
# must render the "link didn't verify" page, not 500.
# ---------------------------------------------------------------------------
check_router_public_path() {
  [ -n "$VANTAGE" ] || { smoke_record "$SMOKE_SEV_ERROR" router_public "no vantage container available"; return; }

  local resp status
  if ! resp="$(smoke_http "$VANTAGE" GET "http://curia-router:8080/claim" --header "X-Forwarded-For: 198.51.100.2")"; then
    smoke_record "$SMOKE_SEV_CRIT" router_public "transport failure: $resp"
  else
    status="$(echo "$resp" | smoke_json_field status)"
    if [ "$status" = "200" ]; then
      smoke_record "$SMOKE_SEV_OK" router_public "anon /claim -> 200"
    else
      smoke_record "$SMOKE_SEV_CRIT" router_public "anon /claim -> HTTP $status (expected 200)"
    fi
  fi

  local marker
  marker="smoketest-$(date +%s)-bogus"
  if ! resp="$(smoke_http "$VANTAGE" GET "http://curia-router:8080/onboard?continuation=$marker" --header "X-Forwarded-For: 198.51.100.3")"; then
    smoke_record "$SMOKE_SEV_CRIT" router_bogus_continuation "transport failure: $resp"
    return
  fi
  status="$(echo "$resp" | smoke_json_field status)"
  if [ "$status" = "500" ]; then
    smoke_record "$SMOKE_SEV_CRIT" router_bogus_continuation \
      "invalid continuation token -> HTTP 500 (should be a graceful 200 'link didn't verify' page) — this is the authdb.ts auth-pool-host regression shape, see docs/ops/system-state-of-record.md §3"
  elif [ "$status" != "200" ]; then
    smoke_record "$SMOKE_SEV_WARN" router_bogus_continuation "invalid continuation token -> HTTP $status (expected 200)"
  else
    smoke_record "$SMOKE_SEV_OK" router_bogus_continuation "invalid continuation token handled gracefully (200)"
  fi
}

# ---------------------------------------------------------------------------
# Check 8 — staff-agent PRODUCTIVITY, not liveness ("alive but idle").
#
# Founder directive 2026-07-17, straight out of the Giles incident: Giles was
# UP (healthz: ok) while it had assembled ZERO dossiers for weeks
# (tier_state: {global:0, per_channel:0, top_ten:0}, dossier_state 0 rows) —
# a healthz that says "fine" while the agent does no work is a lying
# healthz, same disease as every other bug this harness exists to catch.
# Check 1 already proves each sidecar is ALIVE and, for PRISM/Giles,
# proves its immediate DEPENDENCY is reachable; this check proves each
# agent is actually DOING its job, and — this is the part that matters —
# distinguishes "legitimately idle" (nothing has happened yet, so zero
# output is correct) from "should have produced something and didn't"
# (real activity occurred upstream and the agent produced nothing anyway).
# Getting that distinction wrong in either direction is a harness bug: too
# loose and it misses the next Giles; too eager and it cries wolf on a
# quiet user, and a monitor that cries wolf gets muted (the exact "muting
# the monitor" disease logged in docs/history/2026-07/session-2026-07-17-
# beta-gate.md §15).
#
# Each staff agent gets BOTH a self-report read (its own healthz, extended
# for this sweep) AND — where the incident this exists for was itself a
# self-report lie — an independent DB cross-check that does not trust the
# agent's own claim. Same dual-check discipline as Check 1 + Check 2.
# ---------------------------------------------------------------------------

# Giles — channel_messages (real turns happened) vs dossier_state (Giles
# has EVER produced a tier, ignoring TTL so an expired-but-once-populated
# tier still counts as "has worked", not "is broken"). This is a direct DB
# read, independent of Giles' own healthz self-report, because the
# incident this exists for was Giles' healthz looking fine the entire
# time it was dark.
check_staff_productivity_giles() {
  local uid="$1"
  local db="oryn_user_$uid"
  local messages dossier_rows

  if ! messages="$(smoke_psql_ro "$db" "SELECT count(*) FROM channel_messages;")"; then
    smoke_record "$SMOKE_SEV_CRIT" "giles_productivity.user$uid" "channel_messages query FAILED"
    return
  fi
  messages="$(echo "$messages" | tr -d '[:space:]')"

  if ! dossier_rows="$(smoke_psql_ro "$db" "SELECT count(*) FROM dossier_state;")"; then
    smoke_record "$SMOKE_SEV_CRIT" "giles_productivity.user$uid" "dossier_state query FAILED"
    return
  fi
  dossier_rows="$(echo "$dossier_rows" | tr -d '[:space:]')"

  if [ "$messages" = "0" ]; then
    smoke_record "$SMOKE_SEV_OK" "giles_productivity.user$uid" \
      "no channel_messages yet — dossier_state=0 is EXPECTED (legitimately idle), not a fault"
  elif [ "$dossier_rows" = "0" ]; then
    smoke_record "$SMOKE_SEV_CRIT" "giles_productivity.user$uid" \
      "channel_messages=$messages (real turns happened) but dossier_state has NEVER been populated (0 rows, any tier, TTL ignored) — Giles is alive but has assembled ZERO dossiers, ever. This is the exact 2026-07-16 incident shape (healthz: ok while tier_state: 0 for weeks)."
  else
    smoke_record "$SMOKE_SEV_OK" "giles_productivity.user$uid" \
      "channel_messages=$messages, dossier_state has $dossier_rows historical row(s) — Giles has produced output"
  fi
}

# PRISM — two independent signals, deliberately not sharing trust:
#   (a) self-report: :4445/healthz now carries prism_activity.
#       zero_executed_incidents_total, PRISM's own count of "planned writes,
#       executed none" turns (CURIA-PRISM-012). In-memory, resets on
#       restart, but immediate and precise per-turn.
#   (b) independent DB delta: memory_digest_entries vs pages, compared
#       against the last run's snapshot (state file, same idiom as the
#       pages-monotonicity check). Digest growth with zero page growth
#       since the last check IS the "digest without a node" pattern,
#       verified straight against Postgres — no trust in PRISM's self-report
#       at all. Durable across sidecar restarts, unlike (a).
check_staff_productivity_prism() {
  local uid="$1"
  local hermes="hermes-user-$uid"
  local db="oryn_user_$uid"

  local json status body zero_exec turns_total
  if json="$(smoke_healthz_raw "$hermes" 4445)"; then
    status="$(echo "$json" | tail -1)"
    body="$(echo "$json" | sed '$d')"
    # `turns_total` is present iff this sidecar is running 2026-07-17+
    # source. An OLDER sidecar's healthz body simply won't have
    # `prism_activity` at all — smoke_json_field then returns "" for both
    # fields, which is indistinguishable from "field is legitimately absent
    # because we can't tell" unless we check for the block's presence
    # explicitly. Getting this wrong CRITs on stale-deploy (a real but
    # DIFFERENT problem, already caught by sidecar_drift.userN) instead of
    # on the thing this check actually exists to catch — cried wolf on
    # hermes-user-0/1 the first time this ran, before this guard existed.
    turns_total="$(echo "$body" | smoke_json_field prism_activity.turns_total)"
    if [ -z "$turns_total" ]; then
      smoke_record "$SMOKE_SEV_WARN" "prism_productivity.user$uid.self_report" \
        "prism_activity block absent from :4445/healthz (HTTP $status) — hermes-user-$uid is likely running sidecar source from before the 2026-07-17 staff-productivity sweep; see sidecar_drift.user$uid. Falling back to the DB delta check only."
    else
      zero_exec="$(echo "$body" | smoke_json_field prism_activity.zero_executed_incidents_total)"
      if [ -n "$zero_exec" ] && [ "$zero_exec" != "0" ]; then
        smoke_record "$SMOKE_SEV_CRIT" "prism_productivity.user$uid.self_report" \
          "PRISM's own healthz reports zero_executed_incidents_total=$zero_exec — planned writes executed NONE on at least one real turn since the last restart (CURIA-PRISM-012)"
      else
        smoke_record "$SMOKE_SEV_OK" "prism_productivity.user$uid.self_report" "zero_executed_incidents_total=${zero_exec:-0} (HTTP $status)"
      fi
    fi
  else
    smoke_record "$SMOKE_SEV_CRIT" "prism_productivity.user$uid.self_report" "could not reach :4445/healthz: $json"
  fi

  local digest_count pages_count
  if ! digest_count="$(smoke_psql_ro "$db" "SELECT count(*) FROM memory_digest_entries;")"; then
    smoke_record "$SMOKE_SEV_CRIT" "prism_productivity.user$uid.db_delta" "memory_digest_entries query FAILED"
    return
  fi
  digest_count="$(echo "$digest_count" | tr -d '[:space:]')"
  if ! pages_count="$(smoke_psql_ro "$db" "SELECT count(*) FROM pages WHERE deleted_at IS NULL;")"; then
    smoke_record "$SMOKE_SEV_CRIT" "prism_productivity.user$uid.db_delta" "pages query FAILED"
    return
  fi
  pages_count="$(echo "$pages_count" | tr -d '[:space:]')"

  install -d -m 700 -o hllmr -g hllmr "$PAGES_STATE_DIR" 2>/dev/null || install -d -m 700 "$PAGES_STATE_DIR"
  local digest_state="$PAGES_STATE_DIR/user_${uid}.prism_digest_count"
  local pages_state="$PAGES_STATE_DIR/user_${uid}.prism_pages_snapshot"
  local prev_digest="" prev_pages=""
  [ -f "$digest_state" ] && prev_digest="$(cat "$digest_state")"
  [ -f "$pages_state" ] && prev_pages="$(cat "$pages_state")"

  if [ -n "$prev_digest" ] && [ -n "$prev_pages" ]; then
    local digest_delta=$(( digest_count - prev_digest ))
    local pages_delta=$(( pages_count - prev_pages ))
    if [ "$digest_delta" -gt 0 ] && [ "$pages_delta" -le 0 ]; then
      smoke_record "$SMOKE_SEV_CRIT" "prism_productivity.user$uid.db_delta" \
        "memory_digest_entries grew by $digest_delta since the last check but pages count did NOT grow ($prev_pages -> $pages_count) — digest-without-a-node, independent of PRISM's own self-report"
    elif [ "$digest_delta" = "0" ]; then
      smoke_record "$SMOKE_SEV_OK" "prism_productivity.user$uid.db_delta" "no new digest entries since the last check — legitimately idle"
    else
      smoke_record "$SMOKE_SEV_OK" "prism_productivity.user$uid.db_delta" "digest +$digest_delta, pages +$pages_delta since last check — writes are landing"
    fi
  else
    smoke_record "$SMOKE_SEV_OK" "prism_productivity.user$uid.db_delta" "baseline recorded (digest=$digest_count, pages=$pages_count) — nothing to compare yet"
  fi
  echo "$digest_count" > "$digest_state"
  echo "$pages_count" > "$pages_state"
}

# Roz — ingest queue depth + drain_task_alive + oldest_pending_age_secs, all
# from the extended :4448/healthz. "Idle" = empty queue, which is normal and
# not flagged. "Stuck" = either the drain task itself has died (queue can
# never drain regardless of depth) or a job has sat pending far longer than
# the drain loop's own ~2s poll cadence should ever allow.
check_staff_productivity_roz() {
  local uid="$1"
  local hermes="hermes-user-$uid"
  local json status body depth drain_alive oldest_age

  if ! json="$(smoke_healthz_raw "$hermes" 4448)"; then
    smoke_record "$SMOKE_SEV_CRIT" "roz_productivity.user$uid" "could not reach :4448/healthz: $json"
    return
  fi
  status="$(echo "$json" | tail -1)"
  body="$(echo "$json" | sed '$d')"
  if [ "$status" != "200" ]; then
    smoke_record "$SMOKE_SEV_CRIT" "roz_productivity.user$uid" "HTTP $status: $body"
    return
  fi
  depth="$(echo "$body" | smoke_json_field queue.depth)"
  drain_alive="$(echo "$body" | smoke_json_field queue.drain_task_alive)"
  oldest_age="$(echo "$body" | smoke_json_field queue.oldest_pending_age_secs)"

  # `depth` is always an integer (never null) when the extended healthz IS
  # deployed — its absence means the `queue` block itself is missing, i.e.
  # this sidecar predates the 2026-07-17 sweep. Same stale-deploy-vs-broken
  # distinction as the PRISM self-report check above; see that comment.
  if [ -z "$depth" ]; then
    smoke_record "$SMOKE_SEV_WARN" "roz_productivity.user$uid" \
      "queue block absent from :4448/healthz — hermes-user-$uid is likely running sidecar source from before the 2026-07-17 staff-productivity sweep; see sidecar_drift.user$uid. Cannot assess queue health until restarted."
    return
  fi
  if [ "$drain_alive" != "True" ] && [ "$drain_alive" != "true" ]; then
    smoke_record "$SMOKE_SEV_CRIT" "roz_productivity.user$uid" \
      "drain_task_alive=$drain_alive — the ingest queue will never drain until hermes-user-$uid is restarted (depth=${depth:-?})"
    return
  fi
  if [ -z "$depth" ] || [ "$depth" = "0" ]; then
    smoke_record "$SMOKE_SEV_OK" "roz_productivity.user$uid" "queue empty, drain task alive — legitimately idle"
    return
  fi
  if [ -n "$oldest_age" ] && [ "$oldest_age" != "None" ]; then
    local oldest_int="${oldest_age%%.*}"
    if [ -n "$oldest_int" ] && [ "$oldest_int" -gt "$ROZ_STUCK_QUEUE_WARN_SECS" ] 2>/dev/null; then
      smoke_record "$SMOKE_SEV_CRIT" "roz_productivity.user$uid" \
        "queue depth=$depth, oldest pending job has waited ${oldest_int}s (>${ROZ_STUCK_QUEUE_WARN_SECS}s) despite drain_task_alive=true — queue appears stuck, not just busy"
      return
    fi
  fi
  smoke_record "$SMOKE_SEV_OK" "roz_productivity.user$uid" "queue depth=$depth, draining normally (oldest_pending_age_secs=${oldest_age:-n/a})"
}

# Watson — enrichment_queue pending count + oldest pending enqueued_at, from
# the extended :4447/healthz. Watson is a NIGHTLY BATCH agent by design
# (ADR-025) — a full day of "idle" between runs is normal, not a fault, so
# the threshold here is deliberately generous (one nightly cycle + slack).
# This is the one agent where "productive" genuinely means something
# different in kind, not just degree, from the per-turn agents above; see
# the task write-up for why that's worth naming rather than papering over.
check_staff_productivity_watson() {
  local uid="$1"
  local hermes="hermes-user-$uid"
  local json status body pending oldest_iso last_iso

  # Users excluded from the nightly drain (e.g. the user-0 dev-brain, for which
  # web-enrichment is nonsense) legitimately have a queue that never drains — its
  # oldest-pending age grows without bound. That is EXPECTED, not stuck. Report
  # and stop before the age check so the exclusion doesn't read as a fault.
  case " $WATSON_EXCLUDE_UIDS " in
    *" $uid "*)
      smoke_record "$SMOKE_SEV_OK" "watson_productivity.user$uid" \
        "excluded from Watson nightly (WATSON_EXCLUDE_UIDS) — a non-draining queue is expected here, not stuck"
      return
      ;;
  esac

  if ! json="$(smoke_healthz_raw "$hermes" 4447)"; then
    smoke_record "$SMOKE_SEV_CRIT" "watson_productivity.user$uid" "could not reach :4447/healthz: $json"
    return
  fi
  status="$(echo "$json" | tail -1)"
  body="$(echo "$json" | sed '$d')"
  if [ "$status" != "200" ]; then
    smoke_record "$SMOKE_SEV_CRIT" "watson_productivity.user$uid" "HTTP $status: $body"
    return
  fi
  local available
  available="$(echo "$body" | smoke_json_field queue.available)"
  # `queue.available` is present iff this sidecar is running 2026-07-17+
  # source (even in DB-degraded mode it's explicitly `false`, never
  # absent). Same stale-deploy-vs-broken distinction as PRISM/Roz above.
  if [ -z "$available" ]; then
    smoke_record "$SMOKE_SEV_WARN" "watson_productivity.user$uid" \
      "queue block absent from :4447/healthz — hermes-user-$uid is likely running sidecar source from before the 2026-07-17 staff-productivity sweep; see sidecar_drift.user$uid."
    return
  fi
  if [ "$available" != "True" ] && [ "$available" != "true" ]; then
    smoke_record "$SMOKE_SEV_WARN" "watson_productivity.user$uid" \
      "Watson's DB pool is unavailable (SIDECAR_DATABASE_URL unset or asyncpg missing) — running in degraded mode, cannot assess queue health"
    return
  fi
  pending="$(echo "$body" | smoke_json_field queue.pending)"
  oldest_iso="$(echo "$body" | smoke_json_field queue.oldest_pending_enqueued_at)"

  if [ -z "$pending" ] || [ "$pending" = "0" ]; then
    smoke_record "$SMOKE_SEV_OK" "watson_productivity.user$uid" "enrichment queue empty — legitimately idle"
    return
  fi
  if [ -z "$oldest_iso" ] || [ "$oldest_iso" = "None" ]; then
    smoke_record "$SMOKE_SEV_OK" "watson_productivity.user$uid" "pending=$pending, no oldest timestamp yet — nothing to compare"
    return
  fi
  local oldest_epoch now_epoch age
  oldest_epoch="$(smoke_epoch_of_iso "$oldest_iso" 2>/dev/null)" || {
    smoke_record "$SMOKE_SEV_WARN" "watson_productivity.user$uid" "could not parse queue.oldest_pending_enqueued_at='$oldest_iso'"
    return
  }
  now_epoch="$(date -u +%s)"
  age=$(( now_epoch - oldest_epoch ))
  if [ "$age" -le "$WATSON_STUCK_QUEUE_WARN_SECS" ]; then
    smoke_record "$SMOKE_SEV_OK" "watson_productivity.user$uid" "pending=$pending, oldest age=${age}s — within normal nightly cadence"
    return
  fi

  # Oldest pending is older than a nightly cycle. That is NOT stuck on its own:
  # Watson drains oldest-first and is per-run capped, so a burst of intake (e.g.
  # a whole-document ingestion enqueuing hundreds at once) leaves the oldest item
  # aging past one cycle for several days while the queue drains in order. The
  # signal that tells stuck from draining is PROGRESS: has Watson completed
  # anything within the last cycle? `queue.last_completed_at` answers that
  # without a DB round-trip.
  #   - recent completion  → draining a backlog, catching up → WARN (visible, not critical)
  #   - no completion in a cycle → the batch genuinely isn't advancing → CRIT
  last_iso="$(echo "$body" | smoke_json_field queue.last_completed_at)"
  local last_epoch last_age
  if [ -n "$last_iso" ] && [ "$last_iso" != "None" ] \
     && last_epoch="$(smoke_epoch_of_iso "$last_iso" 2>/dev/null)"; then
    last_age=$(( now_epoch - last_epoch ))
    if [ "$last_age" -le "$WATSON_STUCK_QUEUE_WARN_SECS" ]; then
      smoke_record "$SMOKE_SEV_WARN" "watson_productivity.user$uid" \
        "pending=$pending, oldest age=${age}s (>1 cycle) BUT last completion was ${last_age}s ago — draining a backlog oldest-first, catching up, not stuck. Watch if pending keeps growing (intake > drain)."
      return
    fi
  fi
  smoke_record "$SMOKE_SEV_CRIT" "watson_productivity.user$uid" \
    "enrichment_queue oldest pending is ${age}s old (>${WATSON_STUCK_QUEUE_WARN_SECS}s) AND no completion in the last cycle (last_completed_at=${last_iso:-none}) — Watson's nightly batch is genuinely stuck, not just draining"
}

# ---------------------------------------------------------------------------
# Run everything
# ---------------------------------------------------------------------------
for uid in $USER_IDS; do
  check_sidecar_healthz "$uid"
  check_brain_write_precondition "$uid"
  check_mirror_health "$uid"
  check_sidecar_source_drift "$uid"
  check_portal_authed_routes "$uid"
  check_staff_productivity_giles "$uid"
  check_staff_productivity_prism "$uid"
  check_staff_productivity_roz "$uid"
  check_staff_productivity_watson "$uid"
done

# user-99 is the disposable Tier-1/Tier-2 test slot (self-provisioned by this
# harness per docs/ops/smoke-harness.md, torn down/rebuilt off the tenant
# deploy cadence — e.g. fault_inject_selftest.sh mutates it directly) and
# oryn-portal-public is the getcuria.ai marketing/landing pod, which never
# runs the oryn-portal:dev TENANT image in the first place. Neither belongs
# in the "same kind of container must run the same image" comparison below —
# their images are EXPECTED to differ from the tenant fleet at all times, so
# including them turned this check into a permanent false-positive CRIT
# (observed live: hermes-user-99 on hermes-agent-deps:2026-06-07 vs the real
# fleet on :2026-07-18; oryn-portal-user-99/oryn-portal-public on
# 399ae1e7... vs oryn-portal:dev). That is silent-failure-shaped: a monitor
# that cries wolf gets muted, which is how this codebase built its bug list
# in the first place (see Check 4's comment above). Excluding them here does
# NOT skip health-checking them — they still go through checks 1-4/6 in the
# per-uid loop above; they are excluded from THIS image-vs-fleet comparison
# only. Real tenant users (0/1/2/3/...) are never excluded — drift among
# them still CRITs exactly as before.
IMAGE_CONSISTENCY_EXCLUDE_UIDS=(99)

hermes_names=(); portal_names=(); gbrain_names=()
for uid in $USER_IDS; do
  skip=0
  for excl in "${IMAGE_CONSISTENCY_EXCLUDE_UIDS[@]}"; do
    [ "$uid" = "$excl" ] && { skip=1; break; }
  done
  [ "$skip" = 1 ] && continue
  hermes_names+=("hermes-user-$uid")
  portal_names+=("oryn-portal-user-$uid")
  gbrain_names+=("gbrain-user-$uid")
done
# oryn-portal-public intentionally NOT added to portal_names here — see the
# exclusion comment above; it is not part of the tenant image fleet.

check_image_consistency hermes "${hermes_names[@]}"
check_image_consistency portal "${portal_names[@]}"
check_image_consistency gbrain "${gbrain_names[@]}"

check_router_public_path

# ---------------------------------------------------------------------------
# Wrap up
# ---------------------------------------------------------------------------
echo "=== overall severity: $SMOKE_OVERALL ===" >&2

if [ "$WRITE_REPORT" = 1 ]; then
  report_path="$(smoke_write_report "$REPORTS_DIR" tier1)"
  echo "report: $report_path" >&2
  if [ "$SMOKE_OVERALL" -ge 2 ]; then
    body="$(printf '%s\n' "${SMOKE_FAILED_CHECKS[@]}")"
    smoke_write_alert "$ALERTS_DIR" "[curia-prod] smoke-tier1 CRITICAL" \
      "$(printf '%s\n\nFull report: %s\n\nInvestigate: docs/ops/smoke-harness.md\n' "$body" "$report_path")"
  fi
fi

exit "$SMOKE_OVERALL"
