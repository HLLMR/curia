#!/usr/bin/env bash
# /opt/curia/scripts/ralph_check_regression.sh
#
# Companion check for the nightly Ralph corpus run. Compares today's
# result against the prior committed result and surfaces regressions.
#
# Exit codes:
#   0   — no regression (today >= yesterday on cases_passing, no_extras)
#   1   — REGRESSION: cases_passing dropped or negative_clean flipped to false
#   2   — corpus result file missing (run failed)
#   3   — couldn't parse JSON

set -euo pipefail

RESULTS_DIR="/opt/curia/tests/integration/prism_corpus_results"
MODEL_SLUG="anthropic-claude-haiku-4.5"
TODAY="$(date -u +%Y-%m-%d)"
TODAY_FILE="$RESULTS_DIR/${MODEL_SLUG}-${TODAY}.json"

if [[ ! -f "$TODAY_FILE" ]]; then
    echo "ERROR: today's corpus result not found at $TODAY_FILE" >&2
    exit 2
fi

# Pick the most-recent OLDER result file as baseline
BASELINE=$(ls -t "$RESULTS_DIR/${MODEL_SLUG}"-*.json 2>/dev/null \
    | grep -v "${TODAY}" \
    | head -1)

if [[ -z "$BASELINE" ]]; then
    echo "INFO: no prior baseline found — this is the first run, recording as baseline"
    exit 0
fi

python3 - "$TODAY_FILE" "$BASELINE" <<'PYEOF'
import json, sys
try:
    today = json.load(open(sys.argv[1]))
    base = json.load(open(sys.argv[2]))
except (json.JSONDecodeError, KeyError) as e:
    print(f"ERROR: parse: {e}", file=sys.stderr)
    sys.exit(3)

t_pass = today.get("cases_passing", 0)
b_pass = base.get("cases_passing", 0)
t_neg = today.get("negative_clean", False)
b_neg = base.get("negative_clean", False)
t_cleared = today.get("cleared_adr027_bar", False)

print(f"Today:    {t_pass}/{today.get('cases_total','?')}  "
      f"negative_clean={t_neg}  cleared_bar={t_cleared}")
print(f"Baseline: {b_pass}/{base.get('cases_total','?')}  "
      f"negative_clean={b_neg}  ({base.get('run_date','?')})")

regression = False
if t_pass < b_pass:
    print(f"REGRESSION: cases_passing dropped {b_pass} -> {t_pass}", file=sys.stderr)
    regression = True
if b_neg and not t_neg:
    print(f"REGRESSION: negative_clean flipped True -> False", file=sys.stderr)
    regression = True

if regression:
    sys.exit(1)

print("OK: no regression")
PYEOF
