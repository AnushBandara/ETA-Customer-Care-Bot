# Messenger Support Agent V1: Implementation Plan

**Version** 1.8 · **Date** 20 December 2026  
**Changes in 1.8:** temporary Messenger by browser until Meta verification (design v1.42 §33, requirements v2.12, `Docs/messenger-browser-plan.md`): human task B5, stage S30, and pilot S31.  
**Changes in 1.7:** new stage S28 (Telegram Business, design v1.41 §32, requirements v2.11), new human task B4 (Telegram accounts), and new go-live stage S29 (Telegram rules-only pilot), which may run before S20.  
**Changes in 1.6:** new stage S27 (language detector, design v1.34 §29, requirements v2.8), built before S20.  
**Changes in 1.5:** new stage S26 (translate first, design v1.33 §28, requirements v2.7), built before S20.  
**Changes in 1.4:** new stage S25 (files in messages, design v1.32 §27, requirements v2.6), built before S20.  
**Changes in 1.3:** new stage S24 (multiple Pages and languages, design v1.29 §26), built before S20.  
**Changes in 1.2:** every stage is built on its own branch and merged into `main`. The pre-commit hook rejects direct commits to `main`.  
**Changes in 1.1:** every module needs unit tests, integration tests wherever it touches a real service, and a local CI/CD pipeline (`make ci`, pre-commit hook, `make release`).  
**Builds** [technical-design.md](technical-design.md) v1.10, which implements [messenger-support-v1-requirements.md](messenger-support-v1-requirements.md) v2.2  
**Builder** Claude (Claude Code), stage by stage. Human tasks are marked **[HUMAN]**.

---

## 0. How to use this plan

### 0.1 Progress

Claude updates this table at the end of every stage. Values: `todo`, `in progress`, `done`, `blocked (reason)`.

| Stage | Name | Size | Depends on | Status |
| --- | --- | --- | --- | --- |
| S0 | Repository bootstrap | S | none | done |
| S1 | Database schema | M | S0 | done |
| S2 | Test fakes and harness | M | S1 | done |
| S3 | Job system | M | S1 | done |
| S4 | Handoff core and label state | S | S1, S3 | done |
| S5 | Webhook intake | M | S2, S3, S4 | done |
| S6 | Predefined messages core | M | S1 | done |
| S7 | Text and language tools | M | S0 | done |
| S8 | Rules routing | M | S5, S6, S7 | done |
| S9 | Sending | L | S8 | done |
| S10 | Label sync, review, return to bot | M | S9 | done |
| S11 | Budget and blockers | M | S8 | done |
| S12 | Model selection | M | S9, S11 | done |
| S13 | Dashboard foundation | M | S1 | done |
| S14 | Dashboard screens | L | S10, S11, S12, S13 | done |
| S15 | Logging, alerts, watchdog | M | S3, S13 | done |
| S16 | Ops tooling | M | S14 | done |
| S17 | Evaluation tooling | M | S7, S12 | done |
| S18 | Full stack and hardening | L | S14–S17 | done |
| B1 | **[HUMAN]** Accounts and host setup | | none | todo |
| B2 | Initial message drafts | S | S6 | done (working drafts; Sinhala check and real link later) |
| B3 | Meta feasibility on a test Page | M | B1, S9 | done (`Docs/meta-feasibility.md`; ad referral and live error codes in S20) |
| S19 | End-to-end on the test Page | M | S18, B3 | done |
| S24 | Multiple Pages and languages | L | S19 | done |
| S25 | Files in messages | M | S24 | done |
| S26 | Translate first | M | S21, S24 | done (off by default; comparison in `Docs/model-evaluation.md`) |
| S27 | Language detector | M | S26 | done |
| B4 | **[HUMAN]** Telegram accounts and bots | | none | todo |
| S28 | Telegram Business | L | S27, B4.1 | done 2026-12-20 (scripted session passed; merged at the user's request) |
| S29 | Telegram rules-only pilot | S | S28, B4.2 | todo |
| B5 | **[HUMAN]** Bridge computer and staff account | | none | done for the test Page (2026-12-20) |
| S30 | Messenger by browser (temporary) | L | S28, B5 | done 2026-12-20 (30.1 to 30.10); the next-day checks later (user 2026-12-20) |
| S31 | Browser pilot on the real Page | S | S30, B5.3 | todo |
| S20 | Production install and rules-only pilot | M | S19, S24, S25, S26, S27 | todo |
| S21 | Model verification | M | S20, B1 (Vercel) | done: Jev, cut-off 0.90, held-out 94.8% right when the model chooses; approved by the user (`Docs/model-evaluation.md`) |
| S22 | Shadow mode | S | S21 | todo |
| S23 | Model pilot | S | S22 | todo |

Size guide: S is about one Claude session, M is two to three, L is four or more.

```mermaid
flowchart LR
  S0-->S1-->S2 & S3 & S6 & S13
  S0-->S7
  S1-->S3-->S4-->S5
  S2-->S5
  S5 & S6 & S7-->S8-->S9-->S10
  S8-->S11
  S9 & S11-->S12
  S10 & S11 & S12 & S13-->S14
  S3 & S13-->S15
  S14-->S16
  S7 & S12-->S17
  S14 & S15 & S16 & S17-->S18
  S6-->B2
  B1 & S9-->B3
  S18 & B3-->S19-->S20-->S21-->S22-->S23
  S19-->S24-->S25-->S26-->S27-->S20
  S27 & B4-->S28-->S29
  S28 & B5-->S30-->S31
```

S29 does not wait for S20: a Telegram Page needs no Meta verification, so it may go live first (user, 2026-12-19).

Track B runs in parallel. Start **B1 now**, because Meta App Review can take days to weeks (§B1).

### 0.2 Starting a stage

Claude starts every stage session the same way. The user can paste this prompt:

```text
Continue the ETA support build. Read CLAUDE.md, then Docs/implementation-plan.md
(§0 and stage S<N>), then the design sections listed in that stage.
Check backlog.md for where the last session stopped. Work through the stage's tasks in
order, writing tests with each task. Finish with the stage gate.
```

Rules for Claude while building:

1. **Read before writing.** Read the stage, the design sections it lists, and the code that already exists. Reuse helpers instead of duplicating them.
2. **One task at a time.** Write the code and its tests, run `make check`, then commit. If a session ends mid-stage, the backlog shows which task is next.
3. **The design is the spec.** If the design is wrong, unclear, or impossible:
   - Small gap: choose the simplest option that matches the requirements. Record it in design §24 and the backlog.
   - Changes behaviour the user cares about: stop and ask the user.
4. **No stubs pretending to work.** If a later stage owns a piece, leave it out and say so in the backlog. Do not write fake implementations.
5. **Never** read `Data/` except with local scripts (`python -I`). Never commit `Data/`, secrets, `.env`, or backups. Never send customer text to an external service.
6. **Tests use the fakes** (S2) for Meta, the AI Gateway, and Telegram. No test calls a real external service.
7. Follow the Ponytail rules in the design: no unrequested abstractions, standard library and existing dependencies first. Security, validation, and data-safety checks are never simplified away.
8. **Tests are not optional, and Ponytail never trims them.** Every module in `app/` gets unit tests, written with the code (happy path, edge cases, and each error branch). Anything that touches PostgreSQL, Redis, Celery, or HTTP also gets integration tests against the test stack. A bug fix starts with a failing test. A task without its tests is not done.

### 0.3 Stage gate (definition of done)

A stage is done only when all of these are true:

1. Every task in the stage is complete, with the listed tests.
2. Every new or changed module in `app/` has unit tests, plus integration tests if it touches a real service (rule 8).
3. `make ci` passes: a clean test stack, lint, unit tests, integration tests, acceptance tests (from S18), and coverage of at least 90% on `app/`.
4. `/code-review` has been run on the stage's changes, and real findings are fixed.
5. `backlog.md` has an entry for the stage. Any deviation is recorded in design §24.
6. The progress table above is updated.
7. Final commit on the stage branch. Merge it into `main` with `git merge --no-ff`, run `make check` on `main`, then `git tag stage-<N>` on `main` and delete the branch.

Commit messages: `S<N>.<task>: <what changed>`, ending with:

```
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
```

### 0.4 Repository conventions

| Topic | Convention |
| --- | --- |
| Git | Local repository in this folder, no remote. Never commit to `main`; the pre-commit hook rejects it. Each stage starts with `git switch -c stage/s<N>-<slug>` from `main`. Other work uses `docs/`, `fix/`, or `chore/<slug>`. Finished branches merge with `git merge --no-ff` and are deleted. A tag per stage, on `main`. |
| Python | 3.12. Dependencies managed with `uv` (`pyproject.toml` and `uv.lock`). |
| Style | `ruff format` and `ruff check`. Type hints on public functions. No mypy in V1. |
| Database | SQLAlchemy 2.0 sync. All schema changes go through Alembic. Raw SQL is fine where the design shows it. |
| Tests | `tests/unit` (no Docker), `tests/integration` (test PostgreSQL and Redis), `tests/acceptance` (full stack). File names are `test_<area>.py`. Each `app/<area>/<module>.py` has a matching unit test file. |
| CI | Local, since there is no remote. `make ci` is the pipeline. The git pre-commit hook runs `make check` (lint and unit tests) on every commit, and `make ci` runs before every stage tag and every release. Coverage gate: 90% on `app/` (`pytest-cov`). |
| CD | `make release` runs `make ci`, then tags `release-<YYYYMMDD>-<n>`. The production host deploys only release tags, using the runbook upgrade steps (S16). |
| Test stack | `docker-compose.test.yml`, project `eta-test`, PostgreSQL on port 55442 (55432 until S21: another project uses it) and Redis on 56379, so it never touches dev data. |
| Time | UTC in code and the database. `Asia/Colombo` only for display and schedules. |
| Money | Integer micro-USD everywhere. |
| IDs in logs | Internal IDs only, never names, text, or PSIDs. |

---

## Track A: Build

### S0. Repository bootstrap

**Goal:** an empty but working project. Git, dependencies, Docker, test stack, and one passing test.  
**Read:** design §3.2, §4, §5, §19.1.

| # | Task | Output |
| --- | --- | --- |
| 0.1 | `git init`. Write `.gitignore`: `Data/`, `.env`, `secrets/`, `backups/`, `deploy/cloudflared/*.json`, `.venv/`, `__pycache__/`, `.DS_Store`, `eval/data/`, `*.dump.age`. Verify with `git check-ignore -v Data/` and `git status`, which must show no `Data/` files. First commit: `Docs/`, `CLAUDE.md`, `backlog.md`, `futurework.md`. | `.gitignore` |
| 0.2 | `.gitattributes` with `* text=auto eol=lf`. | |
| 0.3 | `uv init`. Runtime dependencies: `fastapi`, `uvicorn[standard]`, `jinja2`, `python-multipart`, `sqlalchemy>=2`, `psycopg[binary]`, `alembic`, `celery[redis]`, `httpx`, `pydantic>=2`, `pydantic-settings`, `argon2-cffi`, `structlog`. Dev dependencies: `pytest`, `pytest-cov`, `respx`, `ruff`, `wordfreq` (S7 only, to generate a word list once). Lock with `uv lock`. | `pyproject.toml`, `uv.lock` |
| 0.4 | `app/config.py`: one `Settings` class (pydantic-settings) with every variable in design §19.1. It reads `/run/secrets/*` when present. With `APP_ENV=prod`, it fails at startup with a clear message listing missing values. | |
| 0.5 | `Dockerfile`: `python:3.12-slim`, apt `postgresql-client` and `age`, `uv sync --frozen --no-dev`, non-root user `app`, `WORKDIR /app`. | |
| 0.6 | `docker-compose.yml` with only `postgres` and `redis` for now (design §3.2 versions and settings). `scripts/dev-secrets.sh` generates `secrets/pg_password.txt` and `secrets/redis_password.txt` with random values if missing. | |
| 0.7 | `docker-compose.test.yml`: project `eta-test`, PostgreSQL 55442, Redis 56379, fixed test passwords, `tmpfs` data so each run starts clean. | |
| 0.8 | `Makefile` targets: `up`, `down`, `test-up`, `test-down`, `lint` (`ruff check . && ruff format --check .`), `fmt`, `test-unit` (`pytest -q tests/unit`), `test-int` (`pytest -q tests/integration`), `test` (all tests), `check` (`lint` then `test-unit`, fast, no Docker), `ci` (`test-down`, `test-up`, `lint`, all tests with coverage, fail under 90%, then `test-down`). | |
| 0.9 | `.env.example` with every variable from design §19.1 and no secret values. `tests/conftest.py` with settings for the test stack. `tests/integration/test_smoke.py` connects to the test PostgreSQL and Redis. `tests/unit/test_config.py` covers `Settings` (secret files, missing values in prod). | |
| 0.10 | `.githooks/pre-commit` runs `make check`. Enable it with `git config core.hooksPath .githooks`. Verify that a commit with a failing unit test is rejected. | `.githooks/pre-commit` |

**Done when:** `make ci` passes on the Mac, the pre-commit hook is active, and `docker compose up -d postgres redis` is healthy.  
**Tag:** `stage-0`.

---

### S1. Database schema

**Goal:** every table from the design, created by Alembic, with seed data.  
**Read:** design §6 (all), §15.6 (blockers), requirements DATA-01.

| # | Task | Output |
| --- | --- | --- |
| 1.1 | `app/db/session.py`: one engine per process, `SessionLocal`, and a `transaction()` context manager that commits or rolls back. | |
| 1.2 | SQLAlchemy models in `app/db/models/`: one file per area (`conversations.py`, `messages.py`, `decisions.py`, `jobs.py`, `handoffs.py`, `budget.py`, `users.py`, `system.py`, `eval.py`). Columns, checks, and uniques exactly as design §6. Partial unique indexes (`one_open_handoff`, `one_active_blocker_per_kind`) and partial indexes as `Index(..., postgresql_where=...)`. | |
| 1.3 | Alembic setup (`alembic.ini`, `migrations/env.py` reading `Settings`). Autogenerate `0001_initial`, then check it by hand against design §6: partial indexes, checks, and the `eval` schema. | `migrations/versions/0001_initial.py` |
| 1.4 | `0002_seed`: default `settings` rows (design §6.7 table), five `label_definitions` (`Converted` disabled), a `NO_CAP` blocker, the current month's `budget_periods` row with cap 0. Also seed `sensitive_terms`: a first list per language for human requests, payment, deposit, withdrawal, refund, complaint, fraud, account security, and age, each tagged `needs_review` in a comment, for B2 review. | |
| 1.5 | Integration tests `tests/integration/test_schema.py`: migrate up and down. Duplicate `(page_id, source_key)` fails. A second open handoff for one conversation fails. A second active blocker of the same kind fails. A second decision for one event fails. A second outbound for one decision fails. Seed rows exist. | |

**Done when:** gate passes, and `alembic upgrade head` then `downgrade base` then `upgrade head` works on the test database.  
**Tag:** `stage-1`.

---

### S2. Test fakes and harness

**Goal:** fake Meta, AI Gateway, and Telegram servers, plus webhook helpers, so every later stage can test without real services.  
**Read:** design §7.2, §10.1, §12.3–12.4, §13.3, §17.5, §21.1.

| # | Task | Output |
| --- | --- | --- |
| 2.1 | `tests/fakes/meta.py`, a FastAPI app. `POST /{v}/me/messages` records the call and returns `{"message_id": ...}` by default. `GET /{v}/{psid}` returns a scripted `first_name`. Custom label list, create, assign, and remove endpoints. `POST /{v}/me/messenger_profile`. Control endpoints: `POST /_script` (next responses: error code, subcode, delay, timeout, 5xx), `GET /_calls`, `POST /_reset`. Optional echo: after a send, POST a signed `message_echoes` event, with the request's `metadata`, to a configured webhook URL. | |
| 2.2 | `tests/fakes/gateway.py`: `POST /v1/chat/completions` returns scripted `{language, choice, suitability}` JSON in the OpenAI response shape, with `usage` and optional cost. Scripts can return malformed output, a timeout, HTTP 402 or a budget error, or 5xx. Records request bodies, so tests can assert no names were sent. | |
| 2.3 | `tests/fakes/telegram.py`: `POST /bot{token}/sendMessage` records messages. | |
| 2.4 | `tests/support/webhook.py`: builders for text, quick reply, postback, attachment (with or without text), referral, bot echo, and staff echo events, plus `sign(body, secret)`. | |
| 2.5 | `tests/support/servers.py`: a pytest fixture that runs any fake app in a background uvicorn thread on a free port and yields its base URL. Add the fakes as optional services in `docker-compose.test.yml` too, for acceptance tests in S18. | |
| 2.6 | `tests/unit/test_fakes.py`: one happy-path and one scripted-error test per fake. | |

**Done when:** gate passes.  
**Tag:** `stage-2`.

---

### S3. Job system

**Goal:** durable jobs in PostgreSQL, Celery delivery, claim and retry, sweeper, per-conversation lock, heartbeats.  
**Read:** design §6.4, §8 (all), requirements QUE-01, QUE-02, REL-01.

| # | Task | Output |
| --- | --- | --- |
| 3.1 | `app/jobs/celery_app.py` with the exact configuration in design §8.3, and queues `inbound`, `send`, `labels`, `profile`, `maintenance`. | |
| 3.2 | `app/jobs/claims.py`: `create_job(session, kind, queue, key, conversation_id, ref_id, due_at)` with `ON CONFLICT (idempotency_key) DO NOTHING`, `claim(job_id)`, `complete(job)`, `retry_later(job, delay, err)`, `fail(job, err)`, `cancel_jobs(session, conversation_id, kinds)`. SQL as design §8.2. | |
| 3.3 | `app/jobs/tasks.py`: the single `run_job` task and a `HANDLERS` dict filled in by later stages. `publish(job_id, queue, countdown=0)`, used after commits. | |
| 3.4 | `app/jobs/sweeper.py`: `sweep_jobs` using the design §8.4 query. | |
| 3.5 | `app/jobs/locks.py`: `conversation_lock(session, conversation_id)` from design §8.5. | |
| 3.6 | Beat schedule in `celery_app.py` with only `sweep_jobs` and `heartbeat` for now. `heartbeat` upserts `heartbeats`. Later stages add their entries. | |
| 3.7 | Tests: unit tests for claim SQL edge cases (not due, already claimed, expired claim). Integration tests with real Celery workers in the test stack (`celery -A app.jobs.celery_app worker` started by a fixture): a published job runs once; two publishes of one job run it once; a job whose Redis message was lost runs after the sweeper; a worker killed mid-job leads to a retry after the claim expires; two tasks for one conversation never hold the lock together. | |

**Done when:** gate passes.  
**Tag:** `stage-3`.

---

### S4. Handoff core and label state

**Goal:** database-only functions to open a silent handoff and record desired label state. Graph sync comes in S10.  
**Read:** design §13.1, §13.3 (first paragraph), requirements HND-01, LBL-01, LBL-02.

| # | Task | Output |
| --- | --- | --- |
| 4.1 | `app/handoff/labels.py`: `set_label(session, conversation_id, key, desired)` upserts `contact_labels` (`desired_seq += 1`, `sync_status = 'pending'`) and creates a `label_sync` job with key `label:<conv>:<key>:<seq>`. Does nothing if the label is disabled or unmapped (S10 surfaces unmapped labels). | |
| 4.2 | `app/handoff/handoff.py`: `open_handoff(session, conv, reason)` per design §13.1. It must be called inside a transaction holding the conversation lock. It sets ownership to `human`, cancels open decisions, queued or authorized outbound messages, and pending `decide`/`send` jobs, then upserts the open handoff (adding the reason) and calls `set_label(..., 'HUMAN_NEEDED', True)`. Writes `audit_log`. Sends nothing. | |
| 4.3 | `resolve_handoff(session, handoff, user, return_to_bot: bool)` per design §13.2. Sets `bot_resume_after = now()` on return. Removes `HUMAN_NEEDED`. | |
| 4.4 | Tests: duplicate open calls make one handoff with merged reasons. Pending jobs and outbound messages are cancelled. A label row and job are created. Resolve with and without return. No row in `outbound_messages` is ever created by a handoff. | |

**Done when:** gate passes.  
**Tag:** `stage-4`.

---

### S5. Webhook intake

**Goal:** the public webhook app, saving events before acknowledging.  
**Read:** design §7 (all), requirements MSG-01 to MSG-04, T01.

| # | Task | Output |
| --- | --- | --- |
| 5.1 | `app/meta/signature.py`: `verify(raw: bytes, header: str | None, secret: str) -> bool` using `hmac.compare_digest`. | |
| 5.2 | `app/meta/parse.py`: Pydantic models for the webhook body, and `to_events(body, page_id, app_id, ignored_echo_ids) -> list[NormalizedEvent]` per design §7.2. Includes fingerprints and actionable flags. Ignores deliveries, reads, reactions, and other Pages. | |
| 5.3 | `app/intake/ingest.py`: `ingest_event(session, ev) -> list[int]` returns new job IDs, per design §7.3. Covers conversation upsert, referral first and last, revision bump, `pending_attachment`, `last_inbound_at`, the debounced `decide` job, the `profile_fetch` job, and staff echo calling `open_handoff(…, 'STAFF_TAKEOVER')`. A bot echo is stored (S9 adds reconciliation). Late events do not bump the revision. | |
| 5.4 | `app/webhook/main.py`: a FastAPI app with only `GET` and `POST /webhooks/meta`, docs disabled, a 256 KB limit, signature check, a per-event transaction (in a threadpool), 503 if the database is down, then publish jobs after commit, catching Redis errors. | |
| 5.5 | Add `webhook` to `docker-compose.yml` (port 8001, internal for now). | |
| 5.6 | Tests: unit tests for signature and parsing (each row in design §7.2). Integration tests for T01: bad signature returns 401 with no rows; wrong Page is ignored; a batch with a duplicate and a new event gives one new row and 200; Redis down still returns 200 and the sweeper later runs the job; database down returns 503; a late event does not bump the revision; referral arriving after the first message; staff echo opens a handoff. | |

**Done when:** gate passes, and `curl` with a signed sample against the running `webhook` container saves an event.  
**Tag:** `stage-5`.

---

### S6. Predefined messages core

**Goal:** message storage, validation, versions, trigger and payload lookup tables, rendering, and names. No UI yet.  
**Read:** design §6.2, §11 (all), requirements §4.3, §4.4, MSG-CAT-01/02, NAME-01/02.

| # | Task | Output |
| --- | --- | --- |
| 6.1 | `app/messages/validate.py`: `validate_version(data, enabled_messages, link_domains) -> list[str]` (error list), implementing every row of design §11.1. | |
| 6.2 | `app/messages/versions.py`: `create_message`, `save_version` (`version = max + 1`), `enable`, `disable`, `archive`. Each rebuilds `message_triggers` and `button_payloads` for that message in the same transaction and writes `audit_log`. Disable and archive cancel queued or authorized outbound messages and open `MESSAGE_DISABLED` handoffs (through S4). | |
| 6.3 | `app/messages/names.py`: `usable_first_name` exactly as design §11.3. | |
| 6.4 | `app/messages/render.py`: `render(version, language, first_name) -> Rendered(text, used_name, quick_replies)`. | |
| 6.5 | `app/tools/messages.py` CLI: `import <file.yaml>` and `export`, to load B2's drafts into the database through the same `validate`/`save_version` path. Imported messages stay **disabled**. YAML format documented at the top of the file. | |
| 6.6 | Tests: every validation rule (pass and fail); version numbering; triggers present only while enabled; disable cancels a queued outbound and opens a handoff; rendering with a Sinhala-script name, a Latin name, an emoji name, a digits name, a 31-character name, and no name; quick-reply labels per language; YAML import and export round trip. | |

**Done when:** gate passes.  
**Tag:** `stage-6`.

---

### S7. Text and language tools

**Goal:** normalization, language detection, affirmations, sensitive-term matching, redaction, and the word lists they need.  
**Read:** design §9.2, §9.4, §10.3, requirements LANG-01/02.

| # | Task | Output |
| --- | --- | --- |
| 7.1 | `app/routing/normalize.py`: `normalize()` as design §9.2. Tests include U+200B inside Sinhala, punctuation, emoji, and case. | Done in S6 (`tests/unit/test_normalize.py`). |
| 7.2 | `scripts/mine_singlish.py` (local only, `python -I`, reads `Data/`, never commits raw text): fixes the encoding, collects Latin-script tokens from customer and Page messages, ranks by frequency, removes tokens that are common English, and writes candidate lists to `eval/data/singlish_candidates.txt` (git-ignored). Claude reviews the top 600 and writes the curated `app/routing/data/singlish.txt` (about 400 tokens, no names). Mark the file `needs fluent review` in its header (futurework item). | `app/routing/data/singlish.txt` |
| 7.3 | `scripts/make_english_list.py`: uses `wordfreq` (dev dependency) to write the top 5,000 English words, minus Singlish tokens, to `app/routing/data/english.txt`. Run once and commit the output. | `app/routing/data/english.txt` |
| 7.4 | `app/routing/language.py`: `detect(text) -> Detection(language, confident, affirmation, reason)` per design §9.4, and `resolve(detection, conversation, menu_choice)` per the resolution table. Thresholds are module constants. | |
| 7.5 | `app/routing/sensitive.py`: `match(normalized, terms) -> topic | None`, whole-word, with terms loaded from the database and cached per task. | |
| 7.6 | `app/routing/redact.py`: `redact(text, first_name, last_name)` per design §10.3. | |
| 7.7 | Tests: a table-driven language test file with at least 60 cases, written by Claude from patterns seen in the data (anonymized, no real names): Sinhala, Singlish, English, mixed with product words, affirmations in each script, emoji-only, and the requirements LANG examples. Redaction tests for Sri Lankan phone formats, emails, URLs, long numbers, and names in both scripts. | |

**Done when:** gate passes, and the language test table reaches 100% on its own cases. Accuracy on real data is measured in S17.  
**Tag:** `stage-7`.

---

### S8. Rules routing

**Goal:** the decide handler for everything except the model. It produces handoffs or `selected` decisions with queued outbound messages.  
**Read:** design §9.1 (phase A), §9.3, §9.5, requirements §4.1, §4.5, T02, T04, T13.

| # | Task | Output |
| --- | --- | --- |
| 8.1 | `app/routing/triggers.py`: `find_trigger(session, normalized, language, conv)` with the `after_message_id` and `window_min` rule, plus ambiguity leading to `NO_MATCH`. | |
| 8.2 | `app/routing/decide.py` phase A, exactly in the design §9.1 order: superseded, human, resume time, attachment or pending attachment, blockers, deadline, then rules (payload, sensitive, trigger, bare affirmation), then variant availability. Writes `decisions` with path, language, reason, and status. Creates `outbound_messages(status='queued')` and a `send` job for selections. When the model would be needed, phase A hands off with `NO_MATCH` for now (S12 replaces this branch), and the backlog notes it. | |
| 8.3 | Payload handling: `BTN:`, `MENU:HUMAN`, `MENU:LANG:<code>` (updates the language, sends nothing), `GET_STARTED` (setting `start_message_key`). | |
| 8.4 | Register `decide` in `HANDLERS`. | |
| 8.5 | Tests (integration, through the webhook with fakes): T02 cases; T04 cases (each attachment type, caption, text 0.5 s after an image); T13 cases; debounce (three quick fragments lead to one decision on the last); event older than 5 minutes gives `STALE_MESSAGE`; blocker active gives `MANUAL_PAUSE` or `BUDGET_PAUSED`; a human-owned conversation gets no decision; turns before `bot_resume_after` are ignored. | |

**Done when:** gate passes.  
**Tag:** `stage-8`.

---

### S9. Sending

**Goal:** authorize and dispatch queued outbound messages through the Graph API, safely, with name lookup and uncertain-send handling.  
**Read:** design §11.3 (name lookup), §12 (all), requirements MSG-05, MSG-07, REL-01, T03, T09, T14.

| # | Task | Output |
| --- | --- | --- |
| 9.1 | `app/meta/graph.py`: an httpx client with base URL, version, and token. `send_message`, `get_first_name`, `list_labels`, `create_label`, `add_label`, `remove_label`, `set_messenger_profile`. Timeouts: send 10 s, profile 2 s, others 10 s. | |
| 9.2 | `app/meta/errors.py`: `classify(response | exception) -> Ok | Retryable | Permanent | Auth | Permission | Uncertain`, per the design §12.4 table. Exhaustive unit tests. | |
| 9.3 | `app/sending/authorize.py` and `dispatch.py`: `handle_send` per design §12.2, with every gate, rendering the current version, `dispatching` committed before the call, and result applied in a second transaction. Includes the review-item hook (`review.create_for(outbound)`, implemented in S10; until then the call site is added in S10, not stubbed). | |
| 9.4 | Profile: `profile_fetch` handler (stores the name and time; on failure stores the time only and does not retry within 30 days). Send-time single lookup (2 s, outside the transaction) when needed. `refresh_profiles` beat entry. | |
| 9.5 | `app/sending/reconcile.py`: bot echo with `metadata = ob:<id>` marks an uncertain or dispatching outbound `sent` (wired into ingest from S5). `resolve_dispatching_sends` beat task: dispatching over 60 s becomes uncertain; uncertain over 120 s opens a `SEND_UNCERTAIN` handoff. | |
| 9.6 | Blocker side effects for Meta errors: `Auth` opens `META_AUTH` and `Permission` opens `META_PERMISSION` (S11 builds the blocker functions; if S11 is not done, create the blocker row directly with the shared helper from `app/budget/blockers.py`, written here first). | |
| 9.7 | Register the `send` and `profile_fetch` handlers. | |
| 9.8 | Tests: T03 (rules path: disabled message, missing variant); T09 (old event, out of order, crash after the Send API call before the commit, then echo versus no echo); rate limit retry, which passes all gates again and expires after the deadline; permanent error leads to a handoff; auth error leads to a blocker; T14 (names, a 3 s profile delay uses the no-name version); a new inbound between decision and send cancels the send; takeover between decision and send cancels it. | |

**Done when:** gate passes, and an end-to-end test (signed webhook to the fake Meta `/me/messages`) sends the right text within the time budget.  
**Tag:** `stage-9`.

---

### S10. Label sync, review, return to bot

**Goal:** labels converge on Meta, every sent reply is reviewable, and staff can hand back to the bot.  
**Read:** design §13.2–13.4, §14, requirements LBL-01/02, REV-01/02, HND-02, T05, T06, T16.

| # | Task | Output |
| --- | --- | --- |
| 10.1 | `label_sync` handler and `reconcile_labels` beat task, per design §13.3, with the `observed_seq` guard, backoff, and `failed_permission` status. | |
| 10.2 | `app/tools/labels.py sync`: list, create, and map the approved labels and store the Graph IDs. | |
| 10.3 | `app/tools/messenger_profile.py push`: Get Started, persistent menu, ice breakers from settings. | |
| 10.4 | `app/review/review.py`: `create_for(outbound)` (all or sample mode), `record_verdict`, `handoff_from_review` (opens `REVIEW_FLAGGED` under lock). Wire `create_for` into the send success path and the echo reconcile path. | |
| 10.5 | `LINK_SENT` effect: messages have a `link_message` flag in the version JSON (add it to S6 validation). On send success, set the label and insert the milestone once. | |
| 10.6 | Tests: T05 (handoff produces no fake Meta send; label failure keeps ownership `human`; return to bot skips backlog); T06 (add then remove with the add delayed converges to removed; staff labels untouched; referral cases); T16 (one review item per sent reply; sample mode at 20% over 500 sends falls in a sensible range; flagged review opens a handoff). | |

**Done when:** gate passes.  
**Tag:** `stage-10`.

---

### S11. Budget and blockers

**Goal:** the spend ledger, admission under concurrency, settlement, blockers, pause and resume, rollover, reconciliation.  
**Read:** design §6.6, §15 (all), requirements BUD-01 to BUD-07, T07, T08.

| # | Task | Output |
| --- | --- | --- |
| 11.1 | `app/budget/blockers.py`: `open_blocker(kind, details)`, `resolve_blocker(kind, user)`, `active_blockers(session)`, plus the on-open side effect: a `maintenance` task that cancels queued outbound messages and hands off with the matching reason. | |
| 11.2 | `app/budget/ledger.py`: `cost_bound(settings, price)`, `admit(session, decision, purpose) -> attempt | None` (design §15.2 SQL with `FOR UPDATE`), `settle(session, attempt, outcome)` (§15.3), `set_cap(session, new, user)` (audit, `NO_CAP` handling, latch when the cap is lowered to or below spend). | |
| 11.3 | `app/budget/reconcile.py`: `record_gateway_total(session, amount, user, release_ids)` with the drift rule that opens `LEDGER_DRIFT`. | |
| 11.4 | `budget_period_rollover` beat task. | |
| 11.5 | Resume rules: `MANUAL_PAUSE` and `BUDGET` resolve only with headroom. Resume never touches handoffs. | |
| 11.6 | Tests: T07 (20 concurrent admissions against a cap that fits 3 give exactly 3; cap equal, above, below; zero cap; cap lowered under spend latches); T08 (timeout keeps the reservation; 402 opens the blocker; restart keeps state; rollover keeps the blocker; reconciliation never double counts); blocker opening cancels queued sends and opens handoffs. | |

**Done when:** gate passes.  
**Tag:** `stage-11`.

---

### S12. Model selection

**Goal:** the model path of the decide handler, plus shadow mode.  
**Read:** design §9.1 (phases B and C), §10 (all), requirements RPL-03, RPL-04, §12 step 5, T03.

| # | Task | Output |
| --- | --- | --- |
| 12.1 | `app/routing/model_client.py`: `select(context) -> ModelOutcome` using the OpenAI-compatible request in design §10.1, the strict JSON schema with the `choice` enum, an 8 s timeout, no retries, the tags rule, and parsing of usage and cost. | |
| 12.2 | Context builder: up to four earlier turns, bot turns as keys, redaction, token-estimate truncation (characters ÷ 3 as a conservative estimate; ponytail note: replace with the real tokenizer if step S21 shows drift). Fixed system prompt as a module constant with a version string. | |
| 12.3 | Replace S8's model-needed branch with phases A (admit), B (call), and C (settle, recheck, act), per design §9.1. Acceptance rules from §10.4. | |
| 12.4 | `MODE` handling: `rules_only` keeps the S8 behaviour. `shadow` hands off with `NO_MATCH` and enqueues a shadow evaluation task that writes `eval.results` and uses the eval key. `live` uses the model. | |
| 12.5 | Tests: T03 model cases (out-of-list key, `HANDOFF`, weak suitability, malformed, injection text); the fake Gateway request body contains no name, phone, or PSID; a revision change during the call supersedes the decision; a blocker opening during the call leads to a handoff and no send; the cap reached by this call means the valid selection goes to staff; shadow mode never touches live tables. | |

**Done when:** gate passes.  
**Tag:** `stage-12`.

---

### S13. Dashboard foundation

**Goal:** a secure dashboard shell: login, sessions, CSRF, roles, users, layout.  
**Read:** design §3.4, §16.1, §18, requirements §2, §9, T12.

| # | Task | Output |
| --- | --- | --- |
| 13.1 | `app/dashboard/main.py`: FastAPI app, Jinja2 with autoescape, local static files (HTMX vendored into `static/`, a small hand-written CSS file), a base layout with navigation by role. | |
| 13.2 | `auth.py`: Argon2id hashing, login and logout, the session table, a cookie exactly as design §16.1, idle and absolute expiry, rate limits from `login_attempts`, and `require(role)` dependencies. | |
| 13.3 | `csrf.py`: a per-session token, a form field and an `X-CSRF-Token` header for HTMX, checked on every non-GET request. | |
| 13.4 | Users page (admin): create, deactivate, change role, reset password. `app/tools/users.py create-admin`. | |
| 13.5 | Add `dashboard` and `caddy` to Compose (design §3.2–3.4), with the Caddyfile and security headers. | |
| 13.6 | Tests: unauthenticated requests redirect to login; a wrong CSRF token returns 403; a rep posting to admin routes gets 403; the login rate limit triggers; cookie flags are correct; a session expires; HTML-escaping of a malicious name and message text. | |

**Done when:** gate passes, and you can log in at `https://localhost` through Caddy on the Mac.  
**Tag:** `stage-13`.

---

### S14. Dashboard screens

**Goal:** every screen in requirements §7, using server-rendered pages and HTMX partials.  
**Read:** design §16.2–16.4, requirements §7, REV-01, MSG-CAT-02, BUD-02.

| # | Task | Output |
| --- | --- | --- |
| 14.1 | **Overview**: metrics from design §16.4 with filters, health strip (heartbeats, queue lengths, oldest job, failed and uncertain sends, label backlog, last backup), alert banner. | |
| 14.2 | **Human queue and conversation**: list oldest first with filters by reason and owner; claim, resolve, and return actions; conversation detail with timeline (customer text, attachment types, bot replies with key, version, and rendered text, button taps, staff echoes, language changes, decision reasons, labels), milestone recording, refresh name, and the partial-history note. Search by reference or name. | |
| 14.3 | **Review queue**: oldest open first, verdict buttons, note, hand to staff, filters, backlog counter. | |
| 14.4 | **Predefined messages**: list with status and counts; editor for the three variants, no-name versions, buttons, triggers, links, description, flags; live validation errors; preview with and without a sample name; enable, disable, archive; version history and diff view. Reps get a read-only view. | |
| 14.5 | **Spend and controls**: all BUD-02 values with markers and timestamps, cap edit, pause and resume, blocker list with resolve, Gateway total form, reconciliation history, spend by day, model, and outcome. | |
| 14.6 | **Settings** (admin): sensitive terms, link domains, review mode and percentage, thresholds, label mapping status with **Sync labels**, Messenger profile fields with **Push to Meta**, start message, active hours. | |
| 14.7 | Tests: one integration test per page for render and main action, with a role check. Message editor round trip (create, error, fix, save, enable, preview). | |

**Done when:** gate passes, and a manual click-through on the Mac covers every screen with seeded demo data (`app/tools/demo.py seed`, dev only).  
**Tag:** `stage-14`.

---

### S15. Logging, alerts, watchdog

**Goal:** safe logs, Telegram and dashboard alerts, and a watchdog that works even when beat is dead.  
**Read:** design §17 (all), requirements DEP-02.

| # | Task | Output |
| --- | --- | --- |
| 15.1 | `app/logging.py`: structlog JSON setup used by every process, the scrubbing processor (§17.1), and httpx and uvicorn access-log levels. | |
| 15.2 | `app/alerts/health.py`: one function per alert rule in §17.3, returning firing or OK with a summary. | |
| 15.3 | `app/alerts/telegram.py`: `send(text)`. Message templates contain no customer data. | |
| 15.4 | `evaluate_alerts` beat task: upsert `alerts`, notify on start, every 30 minutes while firing, and on resolve. | |
| 15.5 | `app/alerts/watchdog.py`: an asyncio loop in the dashboard lifespan every 60 s checking beat and worker heartbeats and the database, sending Telegram directly. | |
| 15.6 | Tests: each rule fires and resolves; notification cadence; the watchdog detects a stale beat; a log-capture test runs a full decide-and-send flow and asserts that no name, text, PSID, or token appears in any log line. | |

**Done when:** gate passes.  
**Tag:** `stage-15`.

---

### S16. Ops tooling

**Goal:** backups, restore, retention, data deletion, and setup commands.  
**Read:** design §18 (data deletion), §19.2–19.4, requirements REL-02.

| # | Task | Output |
| --- | --- | --- |
| 16.1 | `backup_database` task: `pg_dump` piped to `age`, rotation (14 daily, 8 weekly), records success. | |
| 16.2 | `app/tools/restore.py mark`: inserts `RESTORED` and marks dispatching and uncertain sends for review. `Docs/runbook.md` restore steps. | |
| 16.3 | `purge_expired` task: sessions, login attempts, and text retention when set. **Delete customer data** action on the conversation page (admin, audited). | |
| 16.4 | `Docs/runbook.md`: install (design §19.2), upgrade, rotation, backup and restore, “after a power cut” checklist, Windows and macOS host settings (§3.5). Written for a non-developer operator. | |
| 16.5 | Tests: a backup file is produced and decrypts with a test key; restore into a fresh database followed by `mark` blocks automation; purge nulls text and keeps counts; delete removes the name and text. | |
| 16.6 | CD: `make release` (runs `make ci`, then tags `release-<YYYYMMDD>-<n>`). `scripts/upgrade.sh` and `scripts/upgrade.ps1` for the host: check out a release tag, back up, `docker compose up -d --build` (runs migrations), then `scripts/smoke` checks every health endpoint and rolls back to the previous tag on failure. Runbook steps. | |

**Done when:** gate passes, and a full backup-and-restore drill on the Mac works.  
**Tag:** `stage-16`.

---

### S17. Evaluation tooling

**Goal:** an offline dataset, runs, and reports, so model choice and thresholds can be measured.  
**Read:** design §20, requirements §10.

| # | Task | Output |
| --- | --- | --- |
| 17.1 | `eval/import_export.py`, `anonymize.py`, `split.py` per design §20. Output stays in git-ignored `eval/data/`, then goes into the `eval` schema. | |
| 17.2 | Labeling export and import CSV. Claude pre-labels a first 300–500 turns (expected language, acceptable keys from B2's drafts, handoff yes or no, reason) for a fluent human to correct. | |
| 17.3 | `eval/run_eval.py` runs the real `decide` logic in an evaluation mode with no database side effects outside `eval.*`, against the fake Gateway now and the real eval key in S21. | |
| 17.4 | `eval/report.py`: an HTML and CSV report with the EVAL-02 metrics, split by language and by opener versus others, with sample counts. | |
| 17.5 | Run `rules` on the dataset and record the baseline coverage and language accuracy in the backlog. Tune language thresholds on the `tune` split only. | |

**Done when:** gate passes, and the rules-only report exists.  
**Tag:** `stage-17`.

---

### S18. Full stack and hardening

**Goal:** the complete Compose stack running like production on the Mac, with the full acceptance suite.  
**Read:** design §3 (all), §18, §21, §22, requirements §11.

| # | Task | Output |
| --- | --- | --- |
| 18.1 | Final `docker-compose.yml` exactly as design §3.2: all services, networks `backend` (internal), `edge`, `egress`, `lan`, secrets, logging limits, health checks, `migrate` ordering. `cloudflared` stays commented out until B1 provides credentials. Give each worker service a fixed `hostname`, so its heartbeat row survives a rebuild (design §24, S15). Workers and beat need `egress` for Telegram. Mount `./backups:/backups` on the worker that runs `backup_database` (design §24, S16). | |
| 18.2 | `tests/acceptance/`: T01–T17 as end-to-end scenarios driving signed webhooks into the running stack, with the fakes as Compose services (design §21.2 table). | |
| 18.3 | Chaos script `scripts/chaos.sh`: kill `worker-fast` mid-decide, `redis-cli FLUSHALL`, restart `postgres`, then assert no lost or duplicate sends (T17). | |
| 18.4 | Load script `scripts/load.py`: replay anonymized export timing at three times peak through signed webhooks. Report webhook p95 and end-to-end p95 against design §22. | |
| 18.5 | Security checks: from the host, only `127.0.0.1:443` and `LAN_IP:443` are listening; `backend` containers have no internet (`docker compose exec postgres` cannot reach the internet); the webhook app returns 404 for any other path; secrets are absent from `docker inspect` environment values where secret files are used; log grep (T12). | |
| 18.6 | `README.md` at the root: what the project is, dev setup, `make` targets, links to the documents. | |
| 18.7 | Run `/code-review` on the whole codebase. Fix real findings. Update design §24 with every deviation found during the build. | |

**Done when:** all acceptance tests, chaos, and load pass on the Mac, and the gate passes.  
**Tag:** `stage-18`.

---

## Track B: Parallel work

### B1. Accounts and host setup [HUMAN]

Start immediately. Claude can guide each step live. Values go into `.env` or `secrets/` on the machines, never into chat or git.

| # | Task | Gives | Notes |
| --- | --- | --- | --- |
| B1.1 | Create a Meta developer account and a **Business**-type app. Add the **Messenger** product. | `META_APP_ID`, `META_APP_SECRET` | Use a Meta Business account owned by the client. |
| B1.2 | Create a **separate test Facebook Page**. Connect it to the app and generate a Page access token, preferably long-lived through a Business Manager system user. | Test `META_PAGE_ID`, `META_PAGE_ACCESS_TOKEN` | Give the testers' Facebook accounts an app role, so they can message the Page while the app is in development mode. |
| B1.3 | Choose a verify token (any random string). | `META_VERIFY_TOKEN` | |
| B1.4 | **Start App Review early** for `pages_messaging` (and anything the label and profile features need) for the **real ETA Page**. Complete business verification. | Production permissions | Follow `Docs/meta-verification-guide.md`. It blocks S20, not the build. |
| B1.5 | Cloudflare: on the client's account, create the tunnel `eta-test` in Zero Trust (Networks > Tunnels) with the public hostname `hooks-test.<domain>`, path `webhooks/meta`, service `http://webhook:8001`. **Done 2026-11-23:** `hooks-test.etabets.com`. | Connector token in `secrets/tunnel_token.txt`, the hostname | A second tunnel, `eta-prod` (`hooks.<domain>`), is created in S20 (design §3.3). |
| B1.6 | Telegram: create a bot with @BotFather, create a private staff group, add the bot, get the chat ID. | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | |
| B1.7 | Vercel: create an account with AI Gateway enabled. Create two keys (**live**, **eval**), each with its own budget. Confirm the exact Jev model ID and price. | `AI_GATEWAY_KEY_LIVE`, `AI_GATEWAY_KEY_EVAL`, `AI_MODEL`, prices | Needed from S21. BYOK off. |
| B1.8 | Host machine (Windows or Mac) per design §3.5: hardware, Docker Desktop, power settings, auto-login user, UPS, wired network. | Ready host | Needed from S20. |
| B1.9 | Generate an `age` key pair. Store the private key offline (password manager or printed and locked away). | `BACKUP_AGE_RECIPIENT` | Without it, backups cannot be restored. |

**Done when:** every item has a value stored safely, and the backlog lists which items are done, without values.

### B2. Initial message drafts

**Who:** Claude drafts, the user approves.  
**Read:** requirements MSG-CAT-03, §4.4, §4.5. The data rules in `CLAUDE.md`.

1. Locally (`python -I`), find the Page's most repeated replies and the customer questions before them. Output only redacted patterns and counts.
2. Draft 3–5 messages, for example `OPENER_ANSWER`, `OFFER_LINK`, `SEND_LINK`, `REGISTRATION_STEPS`, `REGISTRATION_VIDEO`. Each has `si`, `si-Latn`, and `en` variants written in the Page's existing tone, with `{first_name}` where staff usually use the name, and no-name versions.
3. Add button sets and triggers: the exact opener phrase, and `hari`, `ok`, `ow` after `OFFER_LINK`. Add link domains. Keep payment and bank instructions out (MSG-CAT-03).
4. Draft the sensitive-term list per language (to replace the S1 seed) and the persistent menu labels.
5. Write everything to `seed/messages.yaml` (the S6 import format) and `seed/sensitive_terms.yaml`. Show the user a readable summary for approval.
6. **[HUMAN]** The user or client approves or edits, including all translations and links. The approved files are committed. They are imported **disabled** and enabled later in the dashboard.

**Done when:** approved seed files are committed.

### B3. Meta feasibility on the test Page

**Who:** Claude, with B1.1–B1.5 values.  
**Read:** requirements MSG-06, design §24 “Verify in step 1”.

1. Run the `webhook` and `worker` services against the real test Page through the `eta-test` tunnel (S9's code, `MODE=rules_only`).
2. Prove each item and record the result, with request and response shapes (redacted), in `Docs/meta-feasibility.md`:
   - Webhook verification and a signed POST.
   - Send with quick replies. The echo returns `metadata`.
   - Profile `first_name` for a tester.
   - Custom label list, create, assign, remove, and visibility in the Business Suite inbox.
   - Messenger profile: Get Started, persistent menu, ice breakers.
   - Staff reply in Business Suite arrives as an echo, and its `app_id` is recorded.
   - Conversation Routing: does the app need to be the default responder? What does return-to-bot need?
   - Business Suite deep-link format (if any).
   - Real error codes for rate limits and the outside-window case.
   - Ad referral (test ad or a permitted test event). Is the opener an ad template message?
3. Pin `GRAPH_API_VERSION`. Fill `IGNORED_ECHO_APP_IDS` if needed.
4. Update the code, the fakes, and design §24 where real behaviour differs, and re-run affected tests.

**Done when:** every item is resolved or has a documented workaround.

### B4. Telegram accounts and bots [HUMAN]

Values go into `secrets/` on the machines, never into chat or git (design §32.3). Claude can guide each step live.

| # | Task | Gives | Notes |
| --- | --- | --- | --- |
| B4.1 | **For testing:** a spare SIM and a test Telegram account on it (no Premium), and a second phone or account to act as the customer. In @BotFather, a **test customer bot** (not the alerts bot); in its settings, turn on **Business Mode**. | Test bot token in `secrets/telegram_customer_bot_token.txt` | Needed for S28.1, before any build work. |
| B4.2 | **For live:** ETA chooses the Telegram number and account customers will write to (best: a number kept for support only), takes Telegram Premium on it (user, 2026-12-19), accepts Telegram's Business terms, and creates the **live customer bot** in @BotFather with Business Mode on, owned by an ETA account. ETA decides which staff sign in to the business account on their phones or computers. | Live bot token on the live machine | Needed for S29. Separate from the test bot, like the Meta test and live apps. |
| B4.3 | Cloudflare: add the path `webhooks/telegram` to the tunnel's public hostname, service `http://webhook:8001` (test tunnel for S28, the live one for S29). | Route | Same screen as B1.5. |

**Done when:** B4.1 is ready for S28 and B4.2 and B4.3 for S29, and the backlog lists which are done, without values.

---

## Track C: Go-live

### S19. End-to-end on the test Page

**Goal:** the full stack, built on the Mac, running against the real test Page.

1. Enable `cloudflared` with the `eta-test` tunnel. Point the test app's webhook at it.
2. Import the B2 messages, enable them, set a small cap, and run `MODE=rules_only`.
3. Testers run a scripted session covering the opener, buttons, a language switch, `hari` after an offer, an image, a request for a person, a staff reply in Business Suite, return to bot, review verdicts, disable a message, and pause and resume.
4. Check Telegram alerts by stopping a worker, and the dashboard numbers against what happened.
5. Fix issues, add regression tests, and re-run the acceptance suite.

**Done when:** the scripted session passes with no unexplained behaviour, and the backlog records the results.

### S24. Multiple Pages and languages

**Goal:** one install serves several Pages, each with its own messages, languages, labels, menu, budget, and pause. Admins add Pages and languages in the dashboard.  
**Read:** requirements §3.1, LANG-04, BUD-08, T18, T19; design §26.

| # | Task | Output |
| --- | --- | --- |
| 24.1 | Migration: `languages` (seeded with the three built-in languages), `pages`, and the §26.1 table changes. `app.tools.pages import-env` creates the first Page and assigns existing rows to it. Test the migration on a copy of the dev database. | migration, `app/tools/pages.py` |
| 24.2 | Page tokens: `cryptography` dependency, `PAGE_TOKEN_KEY` secret, `app/meta/tokens.py`, `graph_for(page)` everywhere the single client was used. | |
| 24.3 | Webhook: connected-Page set reloaded every 30 s; unknown and removed Pages ignored. Fake Graph accepts several Page IDs. | |
| 24.4 | Routing: per-Page triggers, payloads, start message, and candidates; Page-scoped blockers; model only for the Page's model languages; prompt language list from the Page (unchanged text for the built-in three). | |
| 24.5 | Language detection by alphabet for added languages; menu items per Page language; editor refuses two languages with one alphabet on a Page. | |
| 24.6 | Budget per Page: admission, settlement, rollover, reconciliation against the sum, Page-null blockers for drift and Gateway rejection. | |
| 24.7 | Dashboard: Page switcher and Page columns; Pages and Languages screens; messages per Page with copy, CSV per Page; Spend per Page and for the key; model switch per Page and language with last evaluation shown. | |
| 24.8 | Evaluation: `page` on cases and results, reports by Page and language. | |
| 24.9 | Tests: unit and integration per design §26.9; acceptance T18 and T19. Update the runbook (adding a Page, keeping `PAGE_TOKEN_KEY` with the backup key). | |

**Done when:** T18 and T19 pass, the current test Page still works after `import-env`, a second test Page answers with its own messages, and the gate passes.  
**Tag:** `stage-24`.

### S25. Files in messages

**Goal:** admins attach up to three pictures, videos, or voice recordings per language to a message, with the text before or after them; the bot sends them as bubbles in order.  
**Read:** requirements MSG-CAT-04, MSG-08, T20; design §27.

| # | Task | Output |
| --- | --- | --- |
| 25.1 | **On the test Page first:** upload a picture, an MP4, an MP3, and an M4A with `message_attachments` and send them with `metadata` and quick replies. Record what Meta does (quick replies on an attachment, echo metadata, playback, limits, the error for a bad attachment ID) in `Docs/meta-feasibility.md`. Adjust §27 if Meta differs. | feasibility notes |
| 25.2 | Migration: `media_files`, `page_media`, `message_versions.files_first`, `outbound_messages.parts`, `parts_sent`, `part_mids`. | migration |
| 25.3 | `app/messages/media.py`: type detection from bytes, size and count checks, store by checksum; validation of `files` in variants (files-only allowed). | |
| 25.4 | Upload to Meta: `ensure_attachment`, the `media_upload` job, re-upload after 80 days. Fake Graph gains `message_attachments`. | |
| 25.5 | Sending: build parts at authorization, one request per part, quick replies on the last, `ob:<id>:<part>`, the result table of §27.4, echo matching with a part. | |
| 25.6 | Dashboard: multipart editor (add, remove, reorder, same for all languages, text before or after), preview, `GET /media/{id}`, file count in the list, files on the review and conversation screens; Caddy body limit. CSV `files` column (export only). | |
| 25.7 | Tests: unit and integration per §27.6; acceptance T20. Runbook: how admins add files; backups now hold them. | |

**Done when:** T20 passes, a reply with a picture, a video, and a voice recording arrives in order on the test Page, and the gate passes.  
**Tag:** `stage-25`.

### S26. Translate first

**Goal:** an option, per Page and language, to translate the customer's turns to English before Jev chooses a message. Off by default; switched on only after an evaluation with translation.  
**Read:** requirements RPL-05, EVAL-02, T21; design §28.

| # | Task | Output |
| --- | --- | --- |
| 26.1 | **Check with the eval key first:** pin the Gemini Flash-Lite model ID on the Gateway, send one translation request with real-shaped redacted Sinhala and Singlish text, and record the answer shape, usage, cost, and latency. Add the `model_prices` row. Adjust §28 if the Gateway differs. | notes in `Docs/model-evaluation.md` |
| 26.2 | Migration: `pages.translate_languages`, `model_attempts.task`, `decisions.translation` and `translation_status`, `eval.runs.translate`, the two settings. Config `TRANSLATE_MODEL`, `TRANSLATE_PRICE_VERSION`. | migration |
| 26.3 | `app/routing/translate.py`: request, schema check, outcome. Fake Gateway serves translation answers. | |
| 26.4 | Decide handler: the second admission, translate in phase B with fallback, content swap and re-trim, 402 handling; shadow follows the switch. Delete customer data and the retention purge null the translation. | |
| 26.5 | Evaluation: `run_eval --translate`, `eval.runs.translate`, reports show it. Run the tune split with and without translation and show the user. | evaluation numbers |
| 26.6 | Dashboard: the switch per Page and language with the "never tested" gate and the last runs; the translation on the review and conversation screens; task on Spend. | |
| 26.7 | Tests per §28.9; acceptance T21. Runbook: how to test and switch on translation. | |

**Done when:** T21 passes, the with-and-without comparison is shown to the user, and the gate passes.  
**Tag:** `stage-26`.

### S27. Language detector

**Goal:** each Page chooses its language detector: word lists (default), AI when unsure, or AI for every message. The model is chosen by testing Jev and Gemini 2.5 Flash-Lite.  
**Read:** requirements LANG-05, EVAL-02, T22; design §29.

| # | Task | Output |
| --- | --- | --- |
| 27.1 | **Check with the eval key first:** a language-only request to Jev (Decisions API) and to Gemini 2.5 Flash-Lite (chat), on made-up Sinhala, Singlish, English, and short turns; record the answer shape, cost, and time. | notes in `Docs/model-evaluation.md` |
| 27.2 | Migration: `pages.language_detector`, `events.ai_language` and `ai_language_status`, `model_attempts.task` gains `detect`, `eval.cases.reply_language`, the settings. Config `DETECT_MODEL`, `DETECT_API`, `DETECT_PRICE_VERSION`. `labels import` fills `reply_language`. | migration |
| 27.3 | `app/routing/detect.py`: both request shapes, the probability floor, parsing. Fake Gateway answers language-only requests. | |
| 27.4 | Phase 0 in the decide handler (no lock): skip rules, admission, call, settle, save on the event; phase A uses an AI language. | |
| 27.5 | `app.evaluation.detect_eval` and its report. Run the tune split for word lists, and AI when unsure and for every message with each model; show the user and pin the model. | evaluation numbers |
| 27.6 | Dashboard: the detector choice per Page with the last results; "found by the AI" on the conversation and review screens. | |
| 27.7 | Tests per §29.8; acceptance T22. Runbook: how to choose the detector. | |

**Done when:** T22 passes, the comparison is shown to the user and the model pinned, and the gate passes.  
**Tag:** `stage-27`.

### S28. Telegram Business

**Goal:** customers who write to the business's Telegram number get the same automated replies as on Messenger, sent by the customer bot on behalf of that account. Handed-off chats stay unread for staff in the Telegram app. Each approved Telegram account is a Page of channel `telegram`.  
**Read:** requirements §3.2 (TG-01 to TG-08), T23, step 1a of §12; design §32, and §7, §12, §26, §27 for the parts it reuses.  
**Prerequisite:** B4.1.

| # | Task | Output |
| --- | --- | --- |
| 28.1 | **On the test account first:** a throwaway script (`scripts/tg_probe.py`, standard library only, not shipped) sets the test bot's webhook to the test tunnel, connects the bot to the test account, and checks the nine questions of design §32.2 with real messages: no Premium, staff messages, bot echoes, button taps, mark as read on phone and desktop, voice formats, the owner's per-chat pause, the customer's first name, `allowed_updates`. Record raw shapes with IDs and names removed. **Stop and ask the user** if check 1, 2, or 5 fails. Adjust §32 for any other difference. | `Docs/telegram-feasibility.md` |
| 28.2 | Migration 0013: `pages.channel`, `telegram_connections`, job kind `tg_read`, blocker kinds `TG_AUTH` and `TG_DISCONNECTED` (Page-only). Config: `TELEGRAM_CUSTOMER_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` from secret files. Log scrub for `bot<digits>:<token>`. Test the migration on a copy of the dev database: Messenger Pages unchanged. | migration, config |
| 28.3 | `app/telegram/parse.py` and `POST /webhooks/telegram`: secret check, one update per request, connection upserts, approved-connection set (reloaded like the Page set), message kinds of §32.5, first name on ingest with no profile job, callback answer in the response body. Fake Telegram gains business updates and the send methods. | |
| 28.4 | `app/telegram/connections.py`: approve, ignore, remove, `TG_DISCONNECTED` on disconnect or lost right, resolve only when connected with `can_reply`. Alert wording for `TG_AUTH` and `TG_DISCONNECTED`. | |
| 28.5 | `app/telegram/client.py` and `errors.py`: `send_message`, `send_attachment`, `upload_attachment` with `business_connection_id`; plain text; inline buttons (if 28.1 check 4 passed); the result table of §32.6 mapped to `Outcome`; channel-aware blockers in the send handler. Files by `file_id` in `page_media`, refused `file_id` uploaded again once, no `media_upload` warm-up (Telegram uploads only with a send); a later bubble waits once on a short 429. | |
| 28.6 | `tg_read` job: made with the sent mark, the skip rules of §32.7, retries for 10 minutes. | |
| 28.7 | Dashboard: channel on Pages and lists; **Telegram accounts waiting** with Approve and Ignore; the Telegram Page screen (connection, rights, warning; Messenger-only settings hidden); the Telegram hint on the conversation page; no label status or Refresh name for Telegram; the 10 MB picture rule in the editor and in copy. | |
| 28.8 | `app/tools/telegram.py` (`set-webhook`, `info`). Runbook: connect a Telegram account (BotFather Business Mode, Telegram Business → Chatbots with reply and read rights, chats to manage, approve in the dashboard), the tunnel path, the two secrets and how to rotate them, and what staff do (unread chats, never the in-chat pause, return to bot in the dashboard). | runbook section |
| 28.9 | Tests per design §32.12, acceptance T23. Then a scripted session on the test account (like S19): a greeting with the name, buttons, a language switch, an image, a voice note, a request for a person, a staff reply in the Telegram app, return to bot, a reply with a picture and a voice recording, disconnecting the bot and resuming, the unread and read states on a phone. Fix issues with regression tests. | backlog results |

**Done when:** T23 passes, the scripted session passes on the test account, Messenger behaviour is unchanged (the full suite and the test Page), and the gate passes.  
**Tag:** `stage-28`.

### S20. Production install and rules-only pilot

**Prerequisites:** B1.4 (App Review approved), B1.8 (host ready), B2 approved, S19 and S24 to S27 done.

1. On the host: clone the repository from the Mac (copy the folder or a `git bundle`, since there is no remote), fill `.env` and `secrets/` for production, and create the `eta-prod` tunnel.
2. Follow `Docs/runbook.md` install. Create the admin and staff users.
3. Turn off the real Page's built-in Meta greetings and automated responses that would double-reply (MSG-06). Record what was changed.
4. Add each real Page in the dashboard (Pages screen), which syncs its labels and pushes its Messenger profile. Set the webhook on the production app. Import and enable the messages. Set each Page's live cap, and the live key's Gateway budget to at least their sum. Use `MODE=rules_only`.
5. Watch the first hours with the user: queue, reviews, alerts, spend (should be 0).
6. Daily for 1–2 weeks: review all replies, fix triggers and messages, export review findings to the evaluation set, run a backup-and-restore drill once on a separate machine.

**Done when:** the pilot meets the first-response and quality targets (requirements §1) or the user decides what to change. The coverage baseline is recorded.

### S29. Telegram rules-only pilot

**Prerequisites:** S28 done, B4.2 and B4.3, a running install (the host, or the Oracle server of design §30) with the live customer bot's token and webhook secret, and a live Vercel key with a cap if the model is used later. Does not wait for S20 (user, 2026-12-19).

1. `python -m app.tools.telegram set-webhook` with the live hostname. Check `info` shows no errors.
2. ETA takes Telegram Premium on its account (user, 2026-12-19: the app shows the Business screens only with Premium) and connects the live customer bot (Settings → Telegram Business → Chatbots), with reply and read rights, and chooses the chats it manages. An admin approves the connection in the dashboard.
3. Copy the messages from the Facebook test Page (or import the CSV) to the Telegram Page, check them in the editor, enable them, set a cap, and use `MODE=rules_only`.
4. Send test messages from a staff phone, then watch the first hours with the user: queue, unread chats in the app, reviews, alerts.
5. Daily for 1–2 weeks: review all replies, fix triggers and messages, and add review findings to the evaluation set.

**Done when:** the pilot meets the first-response and quality targets (requirements §1) on Telegram, or the user decides what to change.

### S21. Model verification

**Prerequisites:** B1.7 keys.

1. Run a single real request with the eval key and confirm the response shape, usage and cost fields, and real token counts against the cost bound. Adjust the margin or tokenizer note (S12.2).
2. Run evaluation on the held-out split: rules alone, rules plus Jev, rules plus one cheaper challenger. Produce reports.
3. Pick the model and thresholds with the user against EVAL-03. Pin `AI_MODEL` and the `model_prices` row.
4. Verify T08 and T11 with the real Gateway in a test environment.

**Done when:** the user approves the model, thresholds, and report.

### S22. Shadow mode

1. Set `MODE=shadow` in production with the eval key and a small Gateway budget.
2. After a few days, staff review shadow results in the evaluation report. Adjust descriptions and thresholds.

**Done when:** shadow precision meets EVAL-03 on reviewed traffic, or the user accepts the gap.

### S23. Model pilot

1. Set `MODE=live` with the live key and cap.
2. Check daily: handoff queue, review results, failed sends, spend.
3. Log results in the backlog. Move ideas that come up to `futurework.md`.

**Done when:** the user signs off V1 against the “V1 is complete” statement in requirements §12.

---

### B5, S30, S31. Messenger by browser (temporary)

The human task B5, the stage S30 (tasks 30.1 to 30.10), and the pilot S31 are written out in [messenger-browser-plan.md](messenger-browser-plan.md) §10. **Done when:** T24 passes, the scripted session passes on the test Page, Messenger API and Telegram behaviour is unchanged, and the gate passes. **Tag:** `stage-30`.

## Risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Meta App Review delay or rejection | Blocks S20 | Start B1.4 now. Build continues on fakes and the test Page. |
| Meta behaves differently from the design (labels, echo metadata, routing) | Rework in S9 and S10 | B3 runs as soon as S9 is done. Fakes are updated from real responses. |
| Singlish detection is weaker than expected | Wrong-language replies | Buttons and the language menu first. Fluent review of the word list. Measure in S17. Hand off when unsure. |
| Host machine sleeps, updates, or loses power | Missed messages | Host settings (§3.5), UPS, watchdog alerts, runbook checklist. |
| Review workload too high | Backlog grows | Sample mode switch (futurework item). |
| Context limits across long builds | Lost thread between sessions | One task per commit, backlog entry per stage, the start prompt in §0.2. |
| Telegram Business behaves differently from its documentation (staff messages not delivered, button taps not delivered, mark as read not shown) | Staff takeover or the unread signal fails | S28.1 checks every open point on a test account before building, and stops for the user on the ones the workflow depends on. |
| Telegram changes Business rules or puts bots back behind Premium | A monthly cost, or the feature stops | Premium is small and optional to add; the Page pauses with an alert if the connection drops (TG-02). |
| Several staff share one Telegram account | Two people answer the same chat, or nobody does | The dashboard queue shows claims; the runbook says to claim before replying. |
