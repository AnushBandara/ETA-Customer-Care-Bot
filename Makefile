.PHONY: up down test-up test-down lint fmt test-unit test-int test check image ci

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
	$(COMPOSE_TEST) down -v --remove-orphans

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
	$(MAKE) test-up && $(MAKE) lint image && $(UV) pytest -q --cov --cov-report=term || status=$$?; \
	$(MAKE) test-down; \
	exit $$status
