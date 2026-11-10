.PHONY: up down test-up test-down lint fmt test-unit test-int test check image ci release stack-up stack-down acceptance

UV := uv run --locked
COMPOSE_TEST := docker compose -f docker-compose.test.yml

# Dev stack
up:
	scripts/dev-secrets.sh
	docker compose up -d --wait

down:
	docker compose down

# Test stack (separate project, tmpfs data)
test-up:
	$(COMPOSE_TEST) up -d --wait

test-down:
	$(COMPOSE_TEST) --profile stack down -v --remove-orphans

# The whole app on the test stack, with the fakes (plan S18). Needs `make image` first.
stack-up:
	$(COMPOSE_TEST) --profile stack up -d --wait

# The app services leave again afterwards: their workers and sweeper would otherwise race
# the in-process integration tests on the same test database.
stack-down:
	$(COMPOSE_TEST) --profile stack rm -sf migrate webhook dashboard worker-fast worker-bg beat \
	  fake-meta fake-gateway fake-telegram

acceptance: stack-up
	status=0; ACCEPTANCE=1 $(UV) pytest -q tests/acceptance || status=$$?; \
	$(MAKE) stack-down; exit $$status

# Code quality
lint:
	$(UV) ruff check .
	$(UV) ruff format --check .

fmt:
	$(UV) ruff check --fix .
	$(UV) ruff format .

# Tests
test-unit:
	$(UV) pytest -q tests/unit

test-int:
	$(UV) pytest -q tests/integration

test:
	$(UV) pytest -q

# Fast gate for every commit (pre-commit hook). No Docker needed.
check: lint test-unit

# The image builds and has the tools the app needs.
image:
	docker build -q -t eta-support:dev .
	docker run --rm eta-support:dev sh -c 'pg_dump --version && age --version && python -c "import app.config" && alembic heads'

# Local CI: clean test stack, lint, image, all tests with coverage. Always tears down.
ci:
	$(MAKE) test-down
	status=0; \
	$(MAKE) test-up && $(MAKE) lint image \
	  && $(UV) pytest -q --cov --cov-report=term tests/unit tests/integration \
	  && $(MAKE) acceptance || status=$$?; \
	$(MAKE) test-down; \
	exit $$status

# CD: only from a clean main that passes CI. Tags release-<YYYYMMDD>-<n>; the host upgrades
# to a tag with scripts/upgrade.sh or scripts/upgrade.ps1 (Docs/runbook.md).
release:
	@test "$$(git rev-parse --abbrev-ref HEAD)" = main || { echo "Release from main only." >&2; exit 1; }
	@test -z "$$(git status --porcelain)" || { echo "Commit or stash your changes first." >&2; exit 1; }
	$(MAKE) ci
	@day=$$(date +%Y%m%d); n=$$(( $$(git tag -l "release-$$day-*" | wc -l) + 1 )); \
	git tag "release-$$day-$$n" && echo "Tagged release-$$day-$$n"
