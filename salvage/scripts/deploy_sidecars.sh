#!/usr/bin/env bash
# deploy_sidecars.sh — make the running sidecar processes match the source.
#
# WHY THIS EXISTS
# Sidecars (PRISM/Giles/Roz/Watson/the MCP proxy) are bind-mounted .py files,
# not baked into the hermes image. Editing one changes the file instantly and
# changes the RUNNING PROCESS not at all — Python read the source at import and
# never looks again. There was no deploy step, so "deploying" meant remembering
# to restart the right containers by hand, and forgetting was silent. That is
# how hermes-user-1 (the founder's real account) ended up running a generation
# behind on 2026-07-16 with every health check reporting 200.
#
# The fix is not more discipline. It is a command.
#
# WHAT IT DOES
# For each provisioned user: if any mounted sidecar file was modified after the
# container started, the process may be running stale bytes — so restart it and
# VERIFY all five loopback processes answer afterwards. Then clear that
# container's smoke drift baseline so Tier 1 re-mints a clean one instead of
# inheriting our doubt.
#
# A restart IS the deploy. `docker restart` re-establishes the bind mount at
# container start, so the new source is picked up; --force-recreate is NOT
# required (verified by experiment 2026-07-16). What a restart cannot do is make
# an already-running process re-read its source — hence this script.
#
# Deliberately conservative: mtime-vs-start can say "maybe stale" when a file
# was rewritten with identical content. The cost of a false positive is one
# extra restart (seconds). The cost of a false negative is a tenant silently
# running last week's brain-writer. Restart.
#
# Usage:
#   scripts/deploy_sidecars.sh                 # deploy every provisioned user
#   scripts/deploy_sidecars.sh --user 0        # just user-0
#   scripts/deploy_sidecars.sh --dry-run       # report, change nothing
#   scripts/deploy_sidecars.sh --force         # restart even if nothing looks stale
#
# Exits non-zero if any container fails to come back healthy. Never silently
# continues past a failed restart — a deploy tool that lies is worse than none.

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USERS_ROOT="${CURIA_USERS_ROOT:-/srv/curia/users}"
SMOKE_BASELINE_DIR="/srv/curia/monitor/state/smoke-tier1/sidecar-baseline"

# MUST match SIDECAR_FILES in scripts/smoke_tier1.sh — the deploy tool and the
# drift detector have to agree on what counts as a sidecar, or one will chase
# what the other ignores.
SIDECAR_FILES=(
  hermes/mcp_proxy_sidecar.py
  hermes/prism.py
  hermes/giles.py
  hermes/watson.py
  hermes/roz.py
  hermes/plugins/web/adapter.py
)

# The loopback processes each hermes container must be running afterwards.
# :4444 gateway (Oryn), :4445 MCP proxy + PRISM, :4446 Giles, :4447 Watson,
# :4448 Roz.
HEALTH_PORTS=(4444 4445 4446 4447 4448)

DRY_RUN=0
FORCE=0
ONLY_USER=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --force)   FORCE=1 ;;
    --user)    ONLY_USER="${2:-}"; shift ;;
    -h|--help) sed -n '2,40p' "$0"; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

log() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }

discover_users() {
  if [ -n "$ONLY_USER" ]; then echo "$ONLY_USER"; return; fi
  local d
  for d in "$USERS_ROOT"/*/; do
    [ -d "$d" ] || continue
    basename "$d"
  done
}

container_started_epoch() {
  local started
  started="$(docker inspect "$1" --format '{{.State.StartedAt}}' 2>/dev/null)" || return 1
  date -u -d "$started" +%s 2>/dev/null
}

# Which sidecar files changed after the process loaded them?
stale_files_for() {
  local started="$1" f mt out=()
  for f in "${SIDECAR_FILES[@]}"; do
    [ -f "$REPO_ROOT/$f" ] || continue
    mt="$(stat -c %Y "$REPO_ROOT/$f" 2>/dev/null)" || continue
    [ "$mt" -gt "$started" ] && out+=("$f")
  done
  printf '%s\n' "${out[@]:-}"
}

verify_healthy() {
  local c="$1" p code bad=()
  for p in "${HEALTH_PORTS[@]}"; do
    code="$(docker exec "$c" sh -c \
      "curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:$p/healthz" 2>/dev/null)"
    [ "$code" = "200" ] || bad+=("$p:${code:-DOWN}")
  done
  if [ "${#bad[@]}" -gt 0 ]; then
    log "  ✗ $c UNHEALTHY after restart: ${bad[*]}"
    log "    logs: docker logs $c --since 2m"
    return 1
  fi
  log "  ✓ $c healthy — all ${#HEALTH_PORTS[@]} processes answering"
  return 0
}

rc=0
deployed=0
skipped=0

for uid in $(discover_users); do
  hermes="hermes-user-$uid"
  if ! docker inspect "$hermes" >/dev/null 2>&1; then
    log "SKIP user-$uid — no $hermes container"
    continue
  fi

  started="$(container_started_epoch "$hermes")" || {
    log "FAIL user-$uid — cannot read StartedAt for $hermes"
    rc=1; continue
  }

  mapfile -t stale < <(stale_files_for "$started" | grep -v '^$' || true)

  if [ "${#stale[@]}" -eq 0 ] && [ "$FORCE" -eq 0 ]; then
    # "Current" is NOT "healthy", and conflating them was a real bug in this
    # script's first version: after a restart that left a sidecar dead, the
    # container's StartedAt was newer than every file, so the next run decided
    # nothing needed deploying, skipped the health check, and exited 0 while
    # Giles was down. A deploy tool reporting green over a dead process is the
    # exact disease this whole effort exists to kill. Verify unconditionally —
    # "nothing to do" must still prove the box is up.
    log "OK   user-$uid — $hermes is current (no sidecar file newer than container start)"
    if [ "$DRY_RUN" -eq 0 ] && ! verify_healthy "$hermes"; then
      log "  ✗ user-$uid is CURRENT but NOT HEALTHY — source is up to date and a process is down."
      rc=1
    fi
    skipped=$((skipped + 1))
    continue
  fi

  if [ "${#stale[@]}" -gt 0 ]; then
    log "STALE user-$uid — $hermes may be running old bytes: ${stale[*]}"
  else
    log "FORCE user-$uid — restarting $hermes though nothing looks stale"
  fi

  if [ "$DRY_RUN" -eq 1 ]; then
    log "  (--dry-run: would 'docker restart $hermes')"
    continue
  fi

  log "  restarting $hermes …"
  if ! docker restart "$hermes" >/dev/null 2>&1; then
    log "  ✗ docker restart $hermes FAILED"
    rc=1; continue
  fi

  # Sidecars are spawned before `hermes gateway run` execs; give them a beat.
  sleep 12
  if verify_healthy "$hermes"; then
    deployed=$((deployed + 1))
    # Drop the stale drift baseline so Tier 1 mints a clean one against the new
    # process, rather than carrying an #UNVERIFIABLE flag we just resolved.
    rm -f "$SMOKE_BASELINE_DIR/${hermes}."* 2>/dev/null || true
  else
    rc=1
  fi
done

log "---"
log "deployed=$deployed already-current=$skipped"
if [ "$rc" -ne 0 ]; then
  log "RESULT: FAILED — at least one container did not come back healthy. Fix before walking away."
else
  log "RESULT: ok — every hermes container is running current sidecar source"
  log "Verify independently: bash scripts/smoke_tier1.sh"
fi
exit $rc
