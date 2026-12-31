#!/usr/bin/env bash
# Install the gitleaks binary pinned by secret-scan.yml into the working directory, checksum first.
# The version and sha256 stay in the workflow's env (scripts/check_staged_secrets.py reads the pin there).
set -euo pipefail
: "${GITLEAKS_VERSION:?set by the workflow env}" "${GITLEAKS_SHA256:?set by the workflow env}"
curl -sSL -o gitleaks.tar.gz \
  "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz"
echo "${GITLEAKS_SHA256}  gitleaks.tar.gz" | sha256sum -c -
tar xzf gitleaks.tar.gz gitleaks
chmod +x gitleaks
