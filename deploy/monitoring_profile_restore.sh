#!/usr/bin/env bash
# monitoring_profile_restore.sh — one command back to the `full` monitoring profile (#6747).
#
# Deploys every stack that owns an alarm the `audit` profile omits, with the profile forced to
# `full` on the command line (a `-c` value overrides cdk.json), so each omitted alarm is created
# again under its own name. The stack list is derived from the registry and the generated
# conditions file (deploy/check_monitoring_profile.py --stacks), never typed here.
#
# It is an AWS write (a `cdk deploy`): run it from an up-to-date main, attended. It goes through
# deploy/cdk_deploy.sh, so the checkout-freshness and live-drift guard, the pinned toolchain and
# the post-deploy sensor self-test all apply. Afterwards set "monitoring_profile" back to "full"
# in cdk/cdk.json (or remove the key) in a PR, so the next ordinary deploy agrees with this one.
#
# What does not come back: the restored alarms' earlier state history.
#
# Usage:
#   bash deploy/monitoring_profile_restore.sh            # deploy
#   bash deploy/monitoring_profile_restore.sh --print    # print the command it would run, and stop
set -euo pipefail
# #6116: under a test runner, real AWS is unreachable from this script (deploy/lib/prod_write_guard.sh)
source "$(dirname "${BASH_SOURCE[0]}")/lib/prod_write_guard.sh"

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

read -r -a STACKS <<< "$(python3 "$ROOT/deploy/check_monitoring_profile.py" --stacks)"
if [ "${#STACKS[@]}" -eq 0 ]; then
    echo "✗ no stack owns an omitted alarm — nothing to restore (is the registry empty?)" >&2
    exit 1
fi

CMD=(bash "$ROOT/deploy/cdk_deploy.sh" "${STACKS[@]}" -- -c monitoring_profile=full)
if [ "${1:-}" = "--print" ]; then
    printf '%s ' "${CMD[@]}"
    echo
    exit 0
fi

echo "→ restoring the full monitoring profile on: ${STACKS[*]}"
exec "${CMD[@]}"
