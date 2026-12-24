.PHONY: setup fast check matrix pins fmt lint shellcheck deadcode coupling type imports test security audit lock licenses migrations semgrep duplication mutation mutation-overview release-plan release-audit e2e proxy-check diagrams site up down

UV := uv run

# One command from a fresh clone to a machine that runs `make check` (ADR 0051): Python
# environment, e2e tooling, .env from the example, and the pre-push hook that runs `make pins`.
setup:
	@command -v uv >/dev/null || { echo "install uv first: https://docs.astral.sh/uv/" >&2; exit 1; }
	@command -v node >/dev/null || { echo "install Node.js $$(sed -n 's/^  NODE_VERSION: "\(.*\)"/\1/p' .github/workflows/ci.yml) (LTS) first" >&2; exit 1; }
	uv sync --locked
	cd e2e && npm ci
	@[ -f .env ] || { cp .env.example .env && echo "created .env from .env.example"; }
	git config core.hooksPath .githooks
	@echo "setup done; run 'make check' before a PR"

# ADR 0058: `fast` is the pull request's fast lane, for trying an idea; `check` is everything the
# merge queue runs that can run without Docker, so run it before asking for review.
fast: lint shellcheck deadcode coupling type imports test security ## The fast lane: about two minutes
check: fast matrix audit lock pins duplication ## Everything a PR must pass locally

fmt:
	$(UV) ruff format .
	$(UV) ruff check --fix .

lint:
	$(UV) ruff format --check .
	$(UV) ruff check .

# The host's shell scripts (the root-run updater among them, and the one run inside the bundled
# identity provider's container, deploy/keycloak), the git hooks and the shell
# scripts that repo skills ship (.claude/skills/<skill>/scripts/*.sh). The shell expands the
# skill pattern, so a file name stays one argument and is never read as code (make's wildcard
# would paste it into the command as text); `set --` drops the pattern only when nothing
# matches, so a dangling link still reaches shellcheck and fails. tests/test_makefile.py holds
# the target to this. The pinned shellcheck from PyPI, so CI and every laptop run the same
# version without Docker.
# renovate: datasource=pypi depName=shellcheck-py
SHELLCHECK_VERSION := 0.12.0.1
shellcheck:
	set -- .claude/skills/*/scripts/*.sh; [ -e "$$1" ] || [ -L "$$1" ] || set --; \
	uvx --from shellcheck-py==$(SHELLCHECK_VERSION) shellcheck scripts/*.sh scripts/updater/*.sh deploy/proxy/*.sh deploy/keycloak/*.sh .githooks/* "$$@"

# ADR 0127: no unused code in app/. vulture runs from PyPI like shellcheck, pinned, never installed
# in the project; its settings are [tool.vulture] in pyproject.toml.
# renovate: datasource=pypi depName=vulture
VULTURE_VERSION := 2.14
deadcode:
	uvx --from vulture==$(VULTURE_VERSION) vulture

# ADR 0127 step 3: the most coupled symbols of app/ stay under the ceilings of
# scripts/coupling_budget.json; raising one is a reviewed edit with a reason.
coupling:
	$(UV) python -m scripts.coupling_budget

type:
	$(UV) mypy

imports:
	$(UV) lint-imports

# Every test except the authorisation matrix sweeps, with the coverage gates; the gates hold
# without the sweeps (ADR 0058).
test:
	$(UV) pytest -n auto -m "not matrix" --cov --cov-report=term --cov-fail-under=75
	$(UV) coverage report --include='app/domain/*,app/i18n/*' --fail-under=90

# The role × admin route sweeps (ADR 0014), without coverage: the full lane only (ADR 0058).
matrix:
	$(UV) pytest -n auto -m matrix

security:
	$(UV) bandit -q -c pyproject.toml -r app/

audit:
	uv export --frozen --no-emit-project --format requirements-txt > .audit-requirements.txt
	$(UV) pip-audit --strict --disable-pip -r .audit-requirements.txt; status=$$?; rm -f .audit-requirements.txt; exit $$status

lock:
	uv lock --check

# ADR 0051: every pinned version is one Renovate can update, and renovate.json is valid.
# renovate: datasource=npm depName=renovate
RENOVATE_VERSION := 44.201.0
pins:
	$(UV) python -m scripts.check_pins
	npx --yes --package renovate@$(RENOVATE_VERSION) renovate-config-validator --strict renovate.json

# Runtime dependencies only (dev tools never ship). Exceptions need an ADR: see docs/adr/0003.
licenses:
	scripts/check-licenses.sh

migrations:
	ENVIRONMENT=dev DATABASE_URL=sqlite+aiosqlite:///$$(mktemp -d)/migrate.db sh -c '$(UV) alembic upgrade head && $(UV) alembic downgrade base && $(UV) alembic upgrade head'

semgrep:
	uvx semgrep --test --config .semgrep/rules.yml .semgrep/rules.py
	uvx semgrep --test --config .semgrep/rules.yml .semgrep/rules.js
	uvx semgrep scan --error --config p/python --config p/owasp-top-ten --config p/secrets --metrics=off --config .semgrep/rules.yml --exclude app/web/static/vendor/webex/meetings.min.js app/

# renovate: datasource=npm depName=jscpd
JSCPD_VERSION := 5.4.2
duplication:
	npx --yes jscpd@$(JSCPD_VERSION)

# Architecture plates in docs/diagrams from scripts/diagrams/content.py. Needs the draw.io desktop
# app and Chrome locally; python-docx is added for this run only (not a project dependency).
# renovate: datasource=pypi depName=python-docx
PYTHON_DOCX_VERSION := 1.2.0
# ADR 0087: the public website, rendered into site/dist/ (serve it with any static server).
site:
	$(UV) python -m scripts.build_site --out site/dist --commit "$$(git rev-parse HEAD)"

diagrams:
	uv run --with python-docx==$(PYTHON_DOCX_VERSION) python -m scripts.diagrams.build

# ADR 0152: mutates the critical modules of scripts/mutation_floors.json; each has to reach the
# minimum of that file (about ten minutes on eight cores).
mutation:
	set -euf; patterns=$$($(UV) python scripts/check_mutation_score.py --patterns); \
	  test -n "$$patterns"; $(UV) mutmut run $$patterns
	$(UV) mutmut results --all true | $(UV) python scripts/check_mutation_score.py

# ADR 0152: mutates all of app/domain and app/i18n and lists every module, weakest first; no
# minimum (an hour and a half on a GitHub runner).
mutation-overview:
	$(UV) mutmut run
	$(UV) mutmut results --all true | $(UV) python scripts/check_mutation_score.py --overview

# What the next release would be, from the commits since the last tag (ADR 0052). Changes
# nothing; docs/runbook.md, "Releasing a version", says what to do with the answer.
release-plan:
	@git fetch --quiet --tags origin
	$(UV) python -m scripts.release_plan

# ADR 0128: optional and occasional. A second model reviews everything since the last release
# (the Codex CLI in a read-only sandbox, as /codex does), on the machine of whoever runs it.
# No check waits for it; findings may be pasted into the release PR under "## Release audit".
release-audit: ## Optional review of everything since the last release by a second model (needs codex)
	scripts/release-audit.sh

# TLS proxy (ADR 0030) against Let's Encrypt's test CA; needs docker.
proxy-check:
	scripts/check-proxy.sh

# Needs a running app (docker compose up) at BASE_URL, default http://127.0.0.1:8000.
e2e:
	cd e2e && npm ci && npx playwright install && npm test && npm run lighthouse

up:
	docker compose up --build

down:
	docker compose down
