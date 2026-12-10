# Life Platform — Developer Makefile (OE-02)
# Usage: make <target>
# All targets run from the repo root.

.PHONY: help test lint syntax preflight deploy-mcp deploy-site deploy-cdk-web \
        deploy-cdk-operational fleet commit clean

PYTHON  := python3
PYTEST  := $(PYTHON) -m pytest
FLAKE8  := $(PYTHON) -m flake8

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-24s\033[0m %s\n", $$1, $$2}'

# ── Testing ──────────────────────────────────────────────────────────────────

test:  ## Run all tests with verbose output
	$(PYTEST) tests/ -v

test-quick:  ## Run tests, stop on first failure
	$(PYTEST) tests/ -x -q

lint:  ## Run flake8 on lambdas/ and mcp/
	$(FLAKE8) lambdas/ mcp/

format:  ## Apply ruff (lint+import-sort) then black. Config in pyproject.toml.
	bash -c 'source deploy/lib/pinned_formatters.sh && "$$(resolve_pinned_formatter ruff)" check --fix lambdas/ mcp/ cdk/ tests/ scripts/ deploy/ qa/'
	bash -c 'source deploy/lib/pinned_formatters.sh && "$$(resolve_pinned_formatter black)" lambdas/ mcp/ cdk/ tests/ scripts/ deploy/ qa/'

format-check:  ## Verify formatting (no changes) — will gate CI once the baseline lands
	bash -c 'source deploy/lib/pinned_formatters.sh && "$$(resolve_pinned_formatter ruff)" check lambdas/ mcp/ cdk/ tests/ scripts/ deploy/ qa/'
	bash -c 'source deploy/lib/pinned_formatters.sh && "$$(resolve_pinned_formatter black)" --check lambdas/ mcp/ cdk/ tests/ scripts/ deploy/ qa/'

preflight:  ## Match CI gates locally: pinned black + ruff + mypy + py_compile + test_shared_modules
	@# #2570: DERIVE the pins from requirements-dev.txt — never retype them here.
	@# This recipe carried black 25.9.0 / ruff 0.14.0 / mypy 2.1.0 long after CI moved
	@# to 26.3.1 / 0.14.14 / 2.3.0, so "make preflight" installed a toolchain that
	@# disagreed with the gate it claims to match — it sat outside the pin guard,
	@# which only read the workflow files. tests/test_formatter_pin_resolution.py now
	@# derives the pin-declaration set from the whole tracked tree.
	@echo "Installing CI-pinned tool versions from requirements-dev.txt…"
	pip install --quiet $$(grep -E '^(black|ruff|mypy)==' requirements-dev.txt)
	@echo "1/5  black --check…"
	bash -c 'source deploy/lib/pinned_formatters.sh && "$$(resolve_pinned_formatter black)" --check lambdas/ mcp/ cdk/ tests/ scripts/ deploy/ qa/'
	@echo "2/5  ruff check…"
	bash -c 'source deploy/lib/pinned_formatters.sh && "$$(resolve_pinned_formatter ruff)" check lambdas/ mcp/ cdk/ tests/ scripts/ deploy/ qa/'
	@echo "3/5  mypy (tier-1 clean-module set)…"
	$(PYTHON) -m mypy --config-file mypy.ini $$($(PYTHON) scripts/mypy_clean_set.py)
	@echo "4/5  py_compile…"
	find lambdas/ mcp/ -name '*.py' -exec $(PYTHON) -m py_compile {} \;
	@echo "5/5  pytest test_shared_modules (matching CI scope)…"
	$(PYTEST) tests/test_shared_modules.py -v --tb=short
	@echo "Preflight passed — CI gates clear."

syntax:  ## Syntax-check all Python files in lambdas/ and mcp/
	find lambdas/ mcp/ -name '*.py' -exec $(PYTHON) -m py_compile {} \;
	@echo "Syntax OK"

check: lint syntax test  ## lint + syntax + test (full pre-deploy check)

# ── Lambda Deploys ────────────────────────────────────────────────────────────

fleet:  ## Push a shared-module change to every function's bundle (#781 retired the old `layer` rebuild step — one bundle, no layer)
	bash deploy/deploy_fleet.sh

deploy-mcp:  ## Deploy MCP Lambda (life-platform-mcp) — mcp-shaped full bundle (#781)
	bash deploy/deploy_lambda.sh life-platform-mcp mcp_server.py

deploy-site-api:  ## Deploy site-api Lambda — full-tree bundle (NOT deploy_lambda.sh: sibling imports, see ci/lambda_map.json)
	bash deploy/deploy_site_api.sh

deploy-anomaly:  ## Deploy anomaly-detector Lambda
	bash deploy/deploy_lambda.sh anomaly-detector lambdas/emails/anomaly_detector_lambda.py

deploy-daily-brief:  ## Deploy daily-brief Lambda
	bash deploy/deploy_lambda.sh daily-brief lambdas/emails/daily_brief_lambda.py

# ── Site Deploys ──────────────────────────────────────────────────────────────

deploy-site:  ## Sync site/ to S3 (averagejoematt.com static pages)
	bash deploy/sync_site_to_s3.sh

# ── CDK Deploys ───────────────────────────────────────────────────────────────

deploy-cdk-web:  ## CDK deploy LifePlatformWeb (us-east-1: CloudFront distributions only; site-api Lambda infra is owned by LifePlatformServe, us-west-2, #793)
	bash deploy/cdk_deploy.sh LifePlatformWeb

deploy-cdk-operational:  ## CDK deploy LifePlatformOperational (us-west-2: ops Lambdas)
	bash deploy/cdk_deploy.sh LifePlatformOperational

cdk-diff:  ## Show CDK diff for all stacks (no deploy)
	cd cdk && npx cdk diff

# ── Git ───────────────────────────────────────────────────────────────────────

commit:  ## Stage all modified tracked files and open commit prompt
	git add -u
	@echo "Staged files:"; git diff --cached --name-only
	@echo "Run: git commit -m 'your message'"

# ── Housekeeping ──────────────────────────────────────────────────────────────

clean:  ## Remove local build/cache cruft (all gitignored; regenerated on demand)
	rm -rf cdk/cdk.out
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .mypy_cache .pytest_cache .ruff_cache cdk/.pytest_cache
	@echo "Cleaned cdk.out + caches. Left intact: .venv, cdk/.venv, datadrops/, qa-screenshots/, captures/."
	@echo "(For the big .venv dirs use: rm -rf .venv cdk/.venv show_and_tell/.venv && reinstall.)"
