#!/usr/bin/env bash
# deploy/archive_qa_sweep.sh — copy a visual-QA sweep directory to the PRIVATE archive prefix (#6223).
#
# This repo is public, so a GitHub run artifact is a public copy of rendered pages that outlives a later
# removal from the site (owner ruling 2026-11-23). The sweep's screenshots + report.json go instead to
#   s3://matthew-life-platform/generated/qa_archive/screenshots/<UTC date>/run-<run id>/
# (anonymous S3 403, CDN 404; 90-day `qa-archive-expire-90d` lifecycle) under the CI diagnosis role's existing
# scoped put on that prefix — no new IAM. Advisory by contract: a copy failure WARNs and exits 0, never reds a sweep.
# Retrieve: aws s3 cp --recursive s3://matthew-life-platform/generated/qa_archive/screenshots/<date>/run-<id>/ .
#
# Usage: bash deploy/archive_qa_sweep.sh <dir> [run-id]   (run-id defaults to $GITHUB_RUN_ID, else "local")
#        bash deploy/archive_qa_sweep.sh --ai-screens <dir>
#   --ai-screens is the #1441 leg, moved here unchanged from visual-qa.yml's inline shell (#4885 ratchet): each
#   AI-narrative page's screenshot (qa_manifest ai_surface facet) to .../screenshots/<date>/<slug>.png.
set -uo pipefail
AWS="${AWS_CLI:-aws}"
if [ "${1:-}" = "--ai-screens" ]; then
  DIR="${2:?usage: archive_qa_sweep.sh --ai-screens <dir>}"
  DATE=$(date -u +%F)
  UPLOADED=0
  for slug in $(${QA_MANIFEST_CMD:-python3 qa/qa_manifest.py} --emit ai-screens); do
    f="${DIR%/}/${slug}.png"
    if [ -f "$f" ]; then
      "$AWS" s3 cp "$f" "s3://matthew-life-platform/generated/qa_archive/screenshots/${DATE}/${slug}.png" --no-progress \
        && UPLOADED=$((UPLOADED+1)) || echo "WARN: upload failed for ${slug} (advisory — #1441 IAM staging)"
    else
      echo "WARN: no screenshot at ${f} (page skipped or capture failed)"
    fi
  done
  echo "qa_archive: ${UPLOADED} AI-surface screenshot(s) archived for ${DATE}"
  exit 0
fi
DIR="${1:?usage: archive_qa_sweep.sh <dir> [run-id]}"
RUN="${2:-${GITHUB_RUN_ID:-local}}"
if [ ! -d "$DIR" ]; then
  echo "::warning::no ${DIR}/ directory — nothing to archive"
  exit 0
fi
DEST="s3://matthew-life-platform/generated/qa_archive/screenshots/$(date -u +%F)/run-${RUN}/"
if "$AWS" s3 cp "${DIR%/}/" "$DEST" --recursive --no-progress --only-show-errors; then
  echo "qa_archive: sweep directory archived privately at ${DEST}"
else
  echo "::warning::private archive of ${DIR}/ failed (advisory)"
fi
exit 0
