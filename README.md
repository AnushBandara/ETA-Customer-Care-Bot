# ETA Customer Care: Messenger Support Bot

A bot for one Facebook Page's Messenger inbox. It answers customers in Sinhala, Singlish, or English with **predefined messages that admins manage in a dashboard**, puts in the customer's first name where a message asks for it, and quietly hands everything else to staff. Every automated reply goes to a review queue, and a monthly AI budget cap stops all automated replies when it is reached.

It runs on one Windows or macOS computer with Docker Desktop. Meta reaches it through a Cloudflare Tunnel, and staff use the dashboard on the office network.

## Documents

| Document | For |
| --- | --- |
| [Requirements](Docs/messenger-support-v1-requirements.md) | What the system must do |
| [Technical design](Docs/technical-design.md) | How it is built |
| [Implementation plan](Docs/implementation-plan.md) | Build stages and progress |
| [Operator runbook](Docs/runbook.md) | Install, backups, restore, upgrades, alerts (for a non-developer) |
| [Backlog](backlog.md) | What was done, and what is next |
| [Future work](futurework.md) | Decisions and ideas for later |

## Development

Needs Docker Desktop and [uv](https://docs.astral.sh/uv/). The repository is local, with no remote.

```sh
uv sync                 # Python 3.12 and the dependencies
make up                 # dev passwords in secrets/, then the whole stack
docker compose exec dashboard python -m app.tools.users create-admin
open https://localhost  # the dashboard, through Caddy
```

Copy `.env.example` to `.env` first. Customer data in `Data/` is personal: read it only with local scripts run as `python -I`, never upload it, and never commit it.

## Make targets

| Target | Does |
| --- | --- |
| `make check` | Lint and unit tests. The git pre-commit hook runs it. |
| `make ci` | The local CI: a clean test stack, lint, the image, unit and integration tests with coverage, then the acceptance tests on the full stack. Required before a stage tag or a release. |
| `make test-up`, `make test-down` | The test PostgreSQL and Redis (ports 55432 and 56379; never dev data). |
| `make stack-up`, `make acceptance` | The whole app on the test stack with fake Meta, AI Gateway, and Telegram, and the acceptance tests T01–T17. |
| `make image` | Build the app image and check it has its tools. |
| `make release` | `make ci`, then tag `release-<date>-<n>` on a clean `main`. |
| `make up`, `make down` | The dev stack. |

Other scripts: `scripts/chaos.sh` (T17 resilience), `scripts/load.py` (load at three times the busiest minute), `scripts/security_check.sh` (ports, network isolation, secrets), `scripts/upgrade.sh` and `scripts/upgrade.ps1` (host upgrades, see the runbook).

## Layout

| Path | Contains |
| --- | --- |
| `app/webhook/` | The public webhook app: only `GET` and `POST /webhooks/meta` |
| `app/dashboard/` | The staff dashboard and the watchdog |
| `app/intake/`, `app/routing/`, `app/sending/`, `app/handoff/`, `app/review/` | Turning messages into decisions, replies, and handoffs |
| `app/budget/`, `app/alerts/`, `app/ops/` | Spending cap and blockers; alerts; backups, purge, smoke check |
| `app/jobs/` | The durable job queue on PostgreSQL, with Celery and Redis as the carrier |
| `app/evaluation/`, `eval/` | Offline evaluation: anonymized cases, runs, reports |
| `app/tools/` | Command-line tools for setup and operations |
| `migrations/` | Database schema (Alembic) |
| `seed/` | The first messages and sensitive terms (working drafts) |
| `tests/` | Unit, integration, and acceptance tests, plus fake external services |
