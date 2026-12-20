# Backlog

A log of all work on this project, oldest first. Add a new entry after every task that changes something (see `CLAUDE.md`).

---

## 2026-11-09 · Session 1: from requirements review to technical design

### 1. Reviewed the project

- **Asked:** “What is this project for?”
- **Found:** no code. The project holds `Docs/messenger-support-v1-requirements.md` (v1.0) and `Data/`, a Facebook Page export from 18–31 October 2026 with 2,857 threads and 25,228 messages.
- **Answer:** the requirements describe a Messenger bot for one Page that answers with approved replies in Sinhala, Singlish, or English, hands off to staff, and has a budget-capped AI. It runs locally with FastAPI and SQLite (in v1.0).

### 2. Explained the requirements simply

- **Asked:** “Tell me very simply, what is the requirement.”
- **Answer:** a six-point summary covering approved replies only, three languages, human handoff, AI spend cap, dashboard, and no double or late sends. 86% of chats open with the same question.

### 3. Requirements v1.1: first improvements

- **Asked:** “Is there any improvement or change you would do? Think hard and do it.”
- **Proposed:** check Meta's built-in tools first, buttons before AI, a simpler budget system, a handoff message, compliance first, a smaller dashboard, success targets.
- **User answers:**
  - Scope: “This is the main idea, you can suggest any improvement.”
  - Product: real-money game, Meta approved, with a gambling licence. *This was later dropped, see step 4.*
  - Budget cap: **stop everything**, including free rule replies.
  - Hosting: **must be local**.
- **Changed (v1.1):** guided buttons and a language menu (§4.4, LANG-03), rules-only pilot, success targets, handoff acknowledgement (HND-03), responsible-gambling routing and RPL-05, dashboard reduced from 7 screens to 4 with evaluations as an offline report, UPS and outage alerts (DEP-02), Sri Lanka PDPA check, single-worker budget admission, weekly reconciliation.
- **Files:** backup `Docs/messenger-support-v1-requirements.v1.0-original.md`. Edited the requirements.
- **Follow-up:** the user asked for a simple explanation of the responsible-gambling and “smaller additions” changes. Explained, with no file changes.

### 4. Requirements v2.0: new direction

- **Asked:** “Don't think about the gambling thing. Answer using predefined messages and pass to a human evaluator silently. Use the user's name when appropriate, like in the test data. Add predefined messages via the dashboard and enable or disable them. Use Celery and Redis. Everything local except the AI APIs and the Meta API.”
- **Data analysis (local, names redacted):** the Page addresses customers by name in 5,470 of 14,341 text messages (2,275 threads), almost always at the start and usually as one name, for example “Hi <name>!”, “Hrii <name> …”, “හරි <name>, …”. The export text needs a Latin-1 to UTF-8 fix.
- **User answers:**
  - Silent mode: **silent handoff, plus review of all bot replies**.
  - Database: **PostgreSQL**.
  - Message management: **admins, live at once**, with versions.
  - Name: **`{first_name}` placeholder** with a no-name fallback.
- **Changed (v2.0, full rewrite):**
  - Removed all gambling and compliance content, including the handoff acknowledgement, RPL-05, and T15.
  - Added silent handoff, the review queue (REV-01/02), the name placeholder (§4.4, MSG-07), and dashboard message management (§4.3).
  - Moved the runtime to Celery, Redis, and PostgreSQL in Docker Compose (QUE-01/02, DEP-01), with concurrent-safe budget admission.
  - Updated the dashboard screens and tests (T14–T17).
  - Kept the general rule that payment, withdrawal, dispute, complaint, and age questions go to staff.
- **Defaults chosen:** a message can be enabled with one language, and a missing language hands off (`NO_VARIANT`). Review sample mode is available as an admin switch.
- **Files:** backup `Docs/messenger-support-v1-requirements.v1.1.md`. Rewrote the requirements.

### 5. Technical design v1.0 and requirements v2.1

- **Asked:** “Create a full technical document for this system.”
- **User answers:**
  - Tunnel: **Cloudflare Tunnel**.
  - Machines: **develop on this Mac, host on Windows (most likely) or Mac**.
  - Alerts: **Telegram bot and the dashboard**.
- **Created:** `Docs/technical-design.md`, covering:
  - architecture, the Compose file, and network isolation
  - the full PostgreSQL schema
  - the job system (claim, sweeper, advisory locks)
  - the routing engine and language detection
  - the model contract and redaction
  - the send state machine and uncertain sends
  - handoff and label sync
  - review, the budget ledger, and the dashboard routes and auth
  - logging, alerts, and the watchdog
  - security
  - operations (install, backup and restore, Windows and Mac host notes)
  - evaluation tooling
  - the test plan mapped to T01–T17
  - performance budget, delivery plan, deviations, and open decisions
- **Design additions:** Caddy for LAN HTTPS, separate webhook and dashboard apps, `cloudflared` as an isolated container, a 1.5 s debounce, and handoff reasons `STAFF_TAKEOVER` and `SEND_FAILED`.
- **Changed (requirements v2.1):** Telegram allowed for alerts, Windows or Mac hosting, tunnel container, new handoff reasons, link to the design.

### 6. Project setup files

- **Asked:** “Set up the CLAUDE.md file. Create a backlog.md with everything we did. Create a futurework.md for anything I say we can do or decide later.”
- **Created:** `CLAUDE.md` (project summary, settled decisions, working rules, customer data rules), `backlog.md` (this file), and `futurework.md`.

### 7. Implementation plan

- **Asked:** “Create a highly detailed implementation plan we can follow stage by stage. The whole thing will be built by Claude.”
- **User answers:**
  - Repository: **this folder, local git only** (no remote).
  - Accounts: **none yet**, so the plan includes guided setup (B1).
  - First messages: **Claude drafts, the user approves** (B2).
  - Order: **build with fakes now**. Real Meta tests run in parallel when accounts are ready.
- **Created:** `Docs/implementation-plan.md`, covering:
  - a progress table and dependency graph
  - a start prompt for each session, rules for Claude, and a stage gate (`make check`, `/code-review`, backlog, tag)
  - Track A build stages S0–S18, each with goal, design sections to read, numbered tasks with files, tests, and done criteria
  - Track B: B1 account and host setup (human), B2 message drafts, B3 Meta feasibility
  - Track C go-live: S19 test Page, S20 production rules-only pilot, S21 model verification, S22 shadow, S23 model pilot
  - a risk table
- **Also:** linked the plan from `CLAUDE.md`, and fixed `docs/` to `Docs/` in the design.

### 8. Testing and CI/CD rule

- **Asked (2026-11-09):** "Every part of this code needs unit tests to make sure everything works, and integration and CI/CD tests too if it can."
- **Decided (defaults, not asked):** local CI, because the repository has no remote. Coverage gate 90% on `app/`.
- **Changed:**
  - Plan v1.1: rule 8 in §0.2 (unit tests for every module, integration tests for anything touching a real service, failing test first for bug fixes). The §0.3 gate now requires `make ci`. §0.4 has CI and CD rows. S0 adds `pytest-cov`, `make test-unit`, `test-int` and `ci`, a `test_config.py`, and task 0.10 (pre-commit hook). S16 adds 16.6 (`make release`, host upgrade scripts with smoke check and rollback).
  - Design v1.1: CI/CD row and test rule in §21.1, change line in §24.
  - `CLAUDE.md`: test rule under working rules, design version 1.1.
- **Files:** `Docs/implementation-plan.md`, `Docs/technical-design.md`, `CLAUDE.md`, `backlog.md`, `futurework.md`.

### 9. Stage S0: repository bootstrap

- **Asked (2026-11-09):** "Start S0. If you have any questions please ask me."
- **Built (tasks 0.1 to 0.10, one commit each):**
  - Local git on `main`. `.gitignore` keeps `Data/`, `.env`, `secrets/`, backups and eval data out. Checked: no `Data/` file is visible to git.
  - `.gitattributes` (LF), uv project for Python 3.12 with the planned dependencies.
  - `app/config.py`: one `Settings` class. It reads env vars and Docker secret files. In prod it stops at startup and lists every missing value. Secret values are hidden in logs and reprs.
  - `Dockerfile` (python 3.12 slim trixie, `pg_dump` 17, `age`, non-root user `app`) and an allow-list `.dockerignore`, so customer data can never enter the image.
  - `docker-compose.yml` (PostgreSQL 16 and Redis 7 on the internal network, no host ports) and `scripts/dev-secrets.sh`.
  - `docker-compose.test.yml` (project `eta-test`, ports 55432 and 56379 on 127.0.0.1, tmpfs).
  - `Makefile`: `up`, `down`, `test-up`, `test-down`, `lint`, `fmt`, `test-unit`, `test-int`, `test`, `check`, `image`, `ci`.
  - `.env.example`, `tests/conftest.py`, and the tests listed below.
  - `.githooks/pre-commit` runs `make check`. Checked: a commit with a failing test is rejected.
- **Tests:** 27, with 100% coverage of `app/`.
  - Unit: settings, secret files, password injection, `.env.example` in step with settings, dev-secrets script.
  - Integration: PostgreSQL 16 and Redis reachable, and Redis refuses clients without a password.
- **CI:** `make ci` passes from a clean stack. Checked that it fails (exit 2) when a test fails, and that it always tears down the test stack.
- **Code review:** 10 findings. Fixed 8: Redis no longer runs as root and no longer shows its password in process args; the script stops if `openssl` fails; empty-password URLs handled; `ci` teardown; `redis` declared; `PYTHONPATH`; stronger env test. Documented 1 (hook checks the working tree). Deferred 1 (secret file permissions on the Windows host, in `futurework.md`).
- **Decisions (defaults, not asked):**
  - In prod, model settings are required only when `MODE` is not `rules_only`, so the rules-only pilot needs no AI key.
  - Settings never read `.env` directly. Compose passes it. Tests set their own values.
  - `wordfreq` is deferred to S7, where it is used.
  - `make ci` also builds the image and checks its tools.
  - The dev data services have no host ports, as the design says. Host-side tests use the test stack.
- **Deviations recorded in design §24:** Redis start command, PostgreSQL TCP health check, trixie base image.
- **Note:** commits use the global git identity `Anushka Sudheera <anushka.bandara@lk.onsystechnologies.com>`. This is easy to change for this repository if needed.
- **Files:** `.gitignore`, `.gitattributes`, `.dockerignore`, `.python-version`, `.env.example`, `.githooks/pre-commit`, `pyproject.toml`, `uv.lock`, `Dockerfile`, `docker-compose.yml`, `docker-compose.test.yml`, `Makefile`, `scripts/dev-secrets.sh`, `app/__init__.py`, `app/config.py`, `tests/conftest.py`, `tests/unit/test_config.py`, `tests/unit/test_env_example.py`, `tests/unit/test_dev_secrets.py`, `tests/integration/test_smoke.py`, `Docs/technical-design.md`, `Docs/implementation-plan.md`, `futurework.md`, `backlog.md`.

### 10. Branch workflow

- **Asked (2026-11-09):** "From now on, you have to create new branches and merge them back to main."
- **Changed (on branch `chore/branch-workflow`, merged with `--no-ff`):**
  - `.githooks/pre-commit` rejects commits on `main`. Merges still work, because they don't run this hook.
  - New `tests/unit/test_pre_commit_hook.py`: a commit on `main` is rejected, a commit on a branch runs `make check`, and a `--no-ff` merge into `main` works.
  - Plan v1.2: the §0.3 gate merges the stage branch into `main`, then tags on `main`. The §0.4 Git row gives the branch names (`stage/s<N>-<slug>`, `docs/`, `fix/`, `chore/`).
  - `CLAUDE.md`: new "Branches" working rule.
- **Checked:** after the merge, a direct commit on `main` was rejected by the hook.
- **Files:** `.githooks/pre-commit`, `tests/unit/test_pre_commit_hook.py`, `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

### 11. Git identity and remote

- **Asked (2026-11-09):** user answered "just keep it local for now" to the git identity question.
- **Decided:** no change. The repository stays local with no remote, and commits keep the global git identity. Added to `futurework.md` under "Decide later".
- **Files:** `futurework.md`, `backlog.md`.

### 12. Stage S1: database schema

- **Asked (2026-11-09):** "start s1. think hard and do it. if you have any questions please ask me". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s1-schema`, tag `stage-1`):**
  - `app/db/base.py`: declarative base, naming convention matching PostgreSQL's own names, shared `IdPk`, `CreatedAt`, `UpdatedAt` types, and `include_name` for Alembic.
  - `app/db/session.py`: one engine per process (`get_engine`), `SessionLocal`, and `transaction()` (commits, or rolls back on error). Sessions run in UTC.
  - `app/db/models/`: every design §6 table in nine files, plus the `eval` schema.
  - Alembic: `alembic.ini`, `migrations/env.py` (reads `Settings`), `0001_initial` (autogenerated, then checked by hand; adds `CREATE SCHEMA eval`), and `0002_seed`.
  - Seed: 11 default settings, 5 labels (`Converted` disabled), an active `NO_CAP` blocker, this month's budget period with cap 0, and 101 draft sensitive terms in 9 topics.
  - The image now includes the migrations; `make image` checks `alembic heads`.
- **Tests:** 99 in total, 100% coverage of `app/`.
  - Unit: session helper, model DDL (tables, keys, partial indexes, types), seed values and term normalization.
  - Integration: UTC sessions, commit and rollback, migrate down to base and up again, the seed downgrade, models match the migrations (including server defaults), every identity rule from the plan, check constraints, defaults, and the seed rows.
- **CI:** `make ci` passes from a clean stack. It first failed because unit and integration tests shared a file name. Fixed with pytest `--import-mode=importlib`, since the `test_<area>.py` convention creates such pairs.
- **Code review:** 10 findings. Fixed 9: `updated_at` now updates on ORM writes; `message_triggers` allows one phrase per language and context, and its redundant phrase index is gone; `login_attempts` index; the seed downgrade keeps later `NO_CAP` rows; the drift check compares server defaults; one shared `include_name`; the design §24 entry; and this backlog entry. Deferred 1 to S3 (see below).
- **Decisions (defaults, not asked):**
  - `eval` table columns defined as a minimum for S12 and S17 (design §6.8).
  - `message_triggers` gets an `id` key and a unique `(phrase, message, language, after_message)` constraint instead of the design's `(phrase, message)` key. Recorded in design §24 (v1.2).
  - `login_attempts` has no primary key, as designed. It is a plain table, not an ORM class.
  - Sensitive terms: English loanwords (deposit, withdraw, password, ...) have no language, so they match in all three languages. The list is a draft; B2 replaces it.
- **Notes for later stages:**
  - **S3:** Celery prefork children must not reuse an engine created before the fork. Call `get_engine().dispose(close=False)` in a `worker_process_init` hook.
  - **S7:** add a test that every seeded term equals `normalize(term)`. The seed uses a frozen copy of the NFC, zero-width, and casefold steps.
- **Files:** `app/db/`, `migrations/`, `alembic.ini`, `tests/unit/test_db_session.py`, `tests/unit/test_db_models.py`, `tests/unit/test_seed_migration.py`, `tests/integration/conftest.py`, `tests/integration/test_db_session.py`, `tests/integration/test_schema.py`, `pyproject.toml`, `Dockerfile`, `.dockerignore`, `Makefile`, `Docs/technical-design.md` (v1.2), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

### 13. B1: temporary Page for UAT

- **Asked (2026-11-09):** "for B1, we will use a temporary facebook page for UAT and finally when it is done we can setup the correct page. do we need to review the app for the UAT?"
- **Answered:** no App Review for UAT. In development mode the app works on the temporary Page for people with an app role (testers must accept the invite). Others get no reply. Review is per app, needed only before the real Page goes live (S20). Start it during UAT, because it needs business verification and a screen recording, which can use the temporary Page. B3 confirms this on the real platform.
- **Changed:** nothing. This matches plan B1.2 and B1.4.

### 14. Stage S2: test fakes and harness

- **Asked (2026-11-09):** "lets start S2". No questions were needed.
- **Built (branch `stage/s2-fakes`, tag `stage-2`):**
  - `tests/fakes/common.py`: call log, scripted responses (`path` filter, `delay`, `timeout`, `status`, `body`), and control routes `/_script`, `/_calls`, `/_reset`.
  - `tests/fakes/meta.py`: Send API, profile `first_name`, custom labels (list, create, assign, remove), Messenger profile. Graph error shortcut (`code`, `subcode`). `/_config` (echo URL, profiles, existing labels) and `/_state`. Optional signed echo with the send's `metadata`.
  - `tests/fakes/gateway.py`: OpenAI-shaped chat completions with scripted `{language, choice, suitability}`, usage, optional `usage.cost`, malformed output, timeout, 402 budget error, 5xx. Default answer is `HANDOFF`.
  - `tests/fakes/telegram.py`: `sendMessage`, with scripted errors such as 429 with `retry_after`.
  - `tests/support/webhook.py`: builders for text, quick reply, postback (with or without mid), attachment (with or without text), referral, bot echo, staff echo; `event`, `sign`, `signed`. Test page, app, and secret constants.
  - `tests/support/servers.py`: `serve(app)` runs any app on a free port in a uvicorn thread. `FakeServer` handle and fixtures `fake_meta`, `fake_gateway`, `fake_telegram` (one server per session, reset per test), loaded with `pytest_plugins`.
  - `docker-compose.test.yml`: the fakes as optional services (profile `fakes`, ports 55081–55083) for S18. Checked by hand: they start healthy and answer, and `make test-up` still starts only PostgreSQL and Redis.
- **Tests:** 128 in total (29 for S2), 100% coverage of `app/`. `make ci` passes.
- **Code review:** 10 findings. Fixed 9: echo only for text sends, unique mids across resets, async control routes, script status rules, 400 for non-object bodies, `ts=0`, `serve()` cleanup, `pytest_plugins`. Not changed: moving the fake tests to `tests/integration`, because the plan puts them in `tests/unit/test_fakes.py` and they need only localhost.
- **Assumptions to check in B3 and S21 (already listed in design §24):** the Gateway's cost field name (`usage.cost` in the fake), and the staff echo `app_id` (`263902037430900` in the builders).
- **Notes for later stages:** S5 should put `TEST_PAGE_ID`, `TEST_APP_ID`, and `TEST_APP_SECRET` from `tests/support/webhook.py` into the test settings. The fake Meta accepts JSON bodies only, so S10's label calls should send JSON.
- **Files:** `tests/fakes/`, `tests/support/`, `tests/conftest.py`, `tests/unit/test_fakes.py`, `docker-compose.test.yml`, `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

### 15. Stage S3: job system

- **Asked (2026-11-09):** "start s3". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s3-jobs`, tag `stage-3`):**
  - `app/jobs/celery_app.py`: design §8.3 config, five queues with their own exchanges and routing keys, beat schedule (`sweep_jobs` every 10 s), worker heartbeat timer, beat scheduler that writes beat's heartbeat, and the fork hook from S1's note.
  - `app/jobs/claims.py`: `create_job` (idempotent), `claim`, `complete`, `retry_later`, `fail`, `cancel_jobs`, and `ClaimLost`.
  - `app/jobs/tasks.py`: `run_job`, `HANDLERS`, `publish`, `publish_after_commit` (dropped on rollback).
  - `app/jobs/sweeper.py`, `app/jobs/locks.py`, `app/jobs/heartbeats.py`.
- **Tests:** 183 in total, 100% coverage of `app/`.
  - Unit: config, queues, beat schedule, heartbeats, fork hook, `run_job` error paths, publishing, lock call.
  - Integration (database): claim edge cases (not due, already claimed, expired claim, finished), fencing, retry and publish after commit, lock waits, cancel, sweeper, `run_job`, lock, heartbeat upsert. The plan calls the claim tests unit tests; they need PostgreSQL, so they are in `tests/integration/test_claims.py`.
  - Integration (real Celery workers and beat): a job runs once; two publishes run it once; a lost message runs after the sweeper; a killed worker's job runs again after its claim expires (the 90 s wait is fast-forwarded in the database); one conversation never runs two jobs at once; workers and beat write heartbeats.
- **Found while testing:**
  - Queues need their own routing keys. Without them, a message for one queue reached all five.
  - On macOS, Celery starts pool children with "spawn", so they import only `include` modules. Handlers must be registered by modules the worker imports. The test worker app adds itself to `include`.
- **Code review:** 10 findings. Fixed 6: attempt cap for jobs that keep killing their worker, lock waits not counted, sweeper throttle for expired claims, heartbeat from a worker timer, connect timeout, ORM heartbeat upsert. Not changed: republishing new jobs at the next sweep (the design's trade-off for fast recovery, at most one duplicate per 30 s), cancelling claimed jobs (the design relies on handler gates), and clock skew (one host). The 10th finding (backlog entry) is this entry.
- **Decisions (defaults, not asked), recorded in design §24 (v1.3):** claim fencing with `ClaimLost`; `retry_later(counts=False)` for lock waits; 5 attempts with backoff for unexpected errors; only the exception type in `last_error` and logs; heartbeats from processes, not queued tasks (plan S3.6 put a `heartbeat` task in the beat schedule).
- **Notes for later stages:** handlers finish jobs in their own transaction (`complete(session, job)`), and use `counts=False` for lock waits. Register handlers in a module that `app.jobs.tasks` imports, so spawned or forked workers all have them. S15 should alert on `failed` jobs and on queue backlog age, since heartbeats no longer show backlog.
- **Files:** `app/jobs/`, `app/db/session.py`, `tests/unit/test_jobs.py`, `tests/unit/test_db_session.py`, `tests/integration/test_claims.py`, `tests/integration/test_jobs_worker.py`, `tests/support/jobs_app.py`, `Docs/technical-design.md` (v1.3), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 16. Stage S4: handoff core and label state

- **Asked (2026-11-09):** "start s4". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s4-handoff`, tag `stage-4`):**
  - `app/handoff/labels.py`: `set_label(session, conv_id, key, desired)`. It records the desired value, raises `desired_seq`, and queues a `label_sync` job (`label:<conv>:<key>:<seq>`, queue `labels`), published after commit. It does nothing for unknown, disabled, or unmapped labels, for an unchanged value, or for removing a label never set.
  - `app/handoff/handoff.py`: `open_handoff(session, conv, reason)` per design §13.1, and `resolve_handoff(session, handoff_id, user_id, return_to_bot)` per §13.2. Both write `audit_log`. Neither sends anything.
  - `app/jobs/locks.py`: `conversation_lock(..., wait=True)` for staff actions, and `holds_conversation_lock`.
- **Tests:** 221 in total, 100% coverage of `app/`. Integration tests cover one handoff with merged reasons, cancelling decisions, outbound rows, and `decide`/`send` jobs (a running send and other job kinds are untouched), the label row and job, unmapped and disabled labels, rollback, resolve with and without return, resolve waiting for the lock, reopening after resolve, and no `outbound_messages` row from any handoff.
- **Found while testing:** an `ON CONFLICT ... WHERE status = 'open'` upsert failed once psycopg prepared the statement (after 5 runs on one connection), because the predicate was a bound parameter. The code now finds or inserts under the lock instead.
- **Code review:** 9 findings. Fixed 6: a deadlock between resolve and open (resolve now takes the lock first), return to bot left `pending_attachment` set, removing an unset label queued a Graph call, repeat opens wrote misleading audit rows, the lock precondition was not checked, and test cleanup was too broad. Left for later stages: 3 (see notes below).
- **Decisions (defaults, not asked), recorded in design §24 (v1.4):** return to bot clears `pending_attachment`; `resolve_handoff` takes a waiting lock; audit rows only for a new handoff or a new reason; label changes only on a real change; decide phase C stops if its decision was cancelled.
- **Notes for later stages:**
  - S5: the staff echo calls `open_handoff`, so ingest must hold the conversation lock. Take it before updating the conversation row.
  - S8: decide phase C must check `decision.status = 'awaiting_model'` (design §9.1, v1.4). Otherwise a takeover followed by a quick return to bot could reply to the backlog.
  - S10: add the return-to-bot Meta routing check once B3 shows how. After `app.tools.labels sync` maps labels, set `HUMAN_NEEDED` on conversations that already have an open handoff.
  - Any later `ON CONFLICT` on a partial index must use a literal `text()` predicate.
- **Files:** `app/handoff/`, `app/jobs/locks.py`, `tests/unit/test_handoff.py`, `tests/unit/test_jobs.py`, `tests/integration/test_handoff.py`, `Docs/technical-design.md` (v1.4), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 17. Stage S5: webhook intake

- **Asked (2026-11-09):** "continue s5". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s5-webhook`, tag `stage-5`):**
  - `app/meta/signature.py`: `verify(raw, header, secret)` with `hmac.compare_digest`.
  - `app/meta/parse.py`: Pydantic models and `to_events(...)` per design §7.2. Each `messaging` item is validated on its own, so one odd item does not lose the batch. Ids stay strings.
  - `app/intake/ingest.py`: `ingest_event` per design §7.3 (conversation, conversation lock, late check, event, referrals, staff takeover, revision, `pending_attachment`, `last_inbound_at`, debounced `decide` job, one `profile_fetch` job). `ingest_batch` runs one transaction per event.
  - `app/webhook/main.py`: `GET` and `POST /webhooks/meta` only, docs off, size limit, signature check, threadpool ingest, 503 on temporary database problems.
  - `docker-compose.yml`: `migrate` and `webhook` services (internal network only for now).
  - `tests/conftest.py`: the fake Meta app and Page settings (S2's note).
- **Tests:** 314 in total, 100% coverage of `app/`. T01 covered: a bad signature returns 401 with no rows, a wrong Page is ignored, a duplicate-plus-new batch gives one new row and 200, Redis down still returns 200 and the sweeper publishes later, database down returns 503, a late event does not bump the revision, a referral after the first message, and a staff echo opens a handoff.
- **Stage check:** a signed sample sent to the running `webhook` container was saved with its `decide` and `profile_fetch` jobs. A bad signature returned 401. The smoke rows were then deleted from the dev database.
- **Local `.env` created** (gitignored) from `.env.example`, with fake dev Meta values (`META_APP_SECRET=dev-app-secret`, test Page and app ids). B1 replaces them with the real UAT values.
- **Code review:** 10 findings. Fixed 8: one bad event made Meta retry forever, bot echoes made crossing customer messages "late", a lock timeout stopped the batch, the lock timeout started too late, pool exhaustion was not treated as an outage, the 256 KB limit could lose batches silently, a referral on an empty message was dropped, and a bad `debounce_ms` value raised. Not changed: the compose anchor builds the same image per service (design §3.2 layout; harmless). The 10th finding (backlog entry) is this entry.
- **Decisions (defaults, not asked), recorded in design §24 (v1.5):** every event takes the conversation lock with a 5 s timeout; "late" means older than the customer's last turn; 1 MB body limit; permanent event failures are logged and skipped instead of returning 503.
- **Notes for later stages:**
  - S9: reconcile `echo_bot` events with uncertain sends (design §12.5); add the `profile_fetch` handler. Until then those jobs wait unclaimed.
  - S15: alert on the "ingest skipped an event" error log and on 413s.
  - S18: put `webhook` on the `edge` network behind the tunnel.
- **Files:** `app/meta/`, `app/intake/`, `app/webhook/`, `docker-compose.yml`, `tests/conftest.py`, `tests/unit/test_meta.py`, `tests/unit/test_webhook.py`, `tests/integration/test_webhook.py`, `Docs/technical-design.md` (v1.5), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 18. Stage S6: predefined messages core

- **Asked (2026-11-09):** "start s6". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s6-messages`, tag `stage-6`):**
  - `app/routing/normalize.py`: `normalize()` per design §9.2 (plan S7.1, built early because trigger phrases are stored normalized).
  - `app/messages/validate.py`: `validate_version(data, key, catalog)` with every rule in design §11.1, plus link, button ID, and duplicate-trigger checks found in review. It returns a list of errors and never raises.
  - `app/messages/versions.py`: `create_message`, `save_version`, `enable`, `disable`, `archive`, `load_catalog`. Each rebuilds `message_triggers` and `button_payloads` and writes `audit_log`. Disable hands off conversations with unsent replies (`MESSAGE_DISABLED`).
  - `app/messages/names.py` and `app/messages/render.py`: `usable_first_name` and `render(version, language, first_name)`.
  - `app/tools/messages.py`: `python -m app.tools.messages import <file> --user <email>` and `export`. The YAML format is documented at the top of the file.
  - PyYAML declared as a direct dependency (it was already installed through uvicorn).
- **Tests:** 503 in total, 100% coverage of `app/`. Every validation rule passes and fails, version numbering, triggers only while enabled, disable cancelling a queued reply and opening a handoff, rendering with Sinhala, Latin, emoji, digits, 31-character, and missing names, quick-reply labels per language, and the YAML round trip.
- **Code review:** 10 findings. Fixed 9: a deadlock between disable and a busy handler (proved by a test that deadlocks on the old code), crashes on wrong YAML types, sentence punctuation stuck to links, links without `https://` passing, duplicate triggers merged silently, Sinhala names with ZWJ rejected, punctuation-only names accepted, duplicate keys in one import file, and a confusing constant name. Not changed: the import reloads the catalog per message (fine for a handful of messages).
- **Decisions (defaults, not asked):**
  - Requirements v2.2 (NAME-02): names may contain the zero-width joiners Sinhala uses inside letters, and must contain a letter. This keeps Sinhala-script names usable, as NAME-02 intends.
  - Design v1.6 §24: validation uses a `Catalog`; trigger overlap treats an empty language or context as "any"; the length limit counts a 30-letter name; YAML import needs `--user`, adds link domains, and never changes status.
- **Notes for later stages:**
  - S9: render with `app.messages.render.render`; catch `NoVariant` and hand off with `NO_VARIANT`. Read `messages.status` without a row lock.
  - S13: the import needs an existing admin (`create-admin`), so B2's files can be loaded once S13 is done.
  - S7: `normalize()` is done. The seed sensitive terms should equal `normalize(term)` (S1 note).
- **Files:** `app/routing/`, `app/messages/`, `app/tools/`, `pyproject.toml`, `uv.lock`, `tests/unit/test_normalize.py`, `tests/unit/test_messages.py`, `tests/integration/test_messages.py`, `Docs/messenger-support-v1-requirements.md` (v2.2), `Docs/technical-design.md` (v1.6), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 19. Stage S7: text and language tools

- **Asked (2026-11-09):** "start s7". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s7-text`, tag `stage-7`):**
  - `scripts/mine_singlish.py` (local, `python -I`): ranks Latin-script tokens from the export. It drops every token that appears in a participant or sender name, common English, and tokens used in fewer than 5 threads. It writes only token counts to the git-ignored `eval/data/singlish_candidates.txt`. Result: 603 candidates from 2,857 threads.
  - `app/routing/data/singlish.txt` (521 tokens): I reviewed the candidates and removed brands, product words, English, place names, and unclear tokens. The file is marked `needs fluent review` (futurework).
  - `scripts/make_english_list.py` and `app/routing/data/english.txt` (4,908 words): wordfreq's top 5,000 minus Singlish.
  - `app/routing/language.py`: `detect` and `resolve` (design §9.4). `app/routing/sensitive.py`: `load_terms` and `match`. `app/routing/redact.py`: `redact` (design §10.3).
  - Dev dependencies: `wordfreq`. `regex` (its dependency) is pinned below 2026.10.26 so only releases at least two weeks old are used.
- **Tests:** 759 in total (616 unit), 100% coverage of `app/`. 70 language cases (Sinhala, Singlish, English, mixed with product words, affirmations, emoji-only), resolution, Sri Lankan phone formats, emails, URLs, long numbers, names in both scripts. The S1 note is checked: every seeded sensitive term equals `normalize(term)`.
- **Code review:** 10 findings, all fixed. The serious one: `.gitignore`'s `Data/` rule also matched `app/routing/data/` (git ignores case on macOS), so the word lists were not committed. The rule is now `/Data/`. Others: Sinhala sentences with English words detected as English, one word ("hi") switching the language, decomposed Sinhala names not redacted, "ok.thanks" and dates or amounts redacted as links and phones, a name like "Phone" breaking placeholders, thread counting per file, shared URL pattern, and the reason for the regex pin.
- **Decisions (defaults, not asked), recorded in design §24 (v1.7):** English needs two English words; the Sinhala share ignores product words; the general phone pattern is narrowed to numbers starting with `+`; sensitive topics beat `human` when both match.
- **Notes for later stages:**
  - S8: call `detect` on the raw text, `resolve` with the conversation, and store `remember` results. Use `is_affirmation` for rule step 4. Load sensitive terms once per job with `load_terms`.
  - S12: `redact(text, conv.first_name)`; conversations have no last name column.
  - S17: tune the thresholds in `language.py` on the evaluation set.
- **Files:** `.gitignore`, `scripts/mine_singlish.py`, `scripts/make_english_list.py`, `app/routing/`, `pyproject.toml`, `uv.lock`, `tests/unit/test_language.py`, `tests/unit/test_redact.py`, `tests/unit/test_sensitive.py`, `tests/integration/test_sensitive.py`, `Docs/technical-design.md` (v1.7), `Docs/implementation-plan.md`, `CLAUDE.md`, `futurework.md`, `backlog.md`.

---

### 20. Stage S8: rules routing

- **Asked (2026-11-09):** "start s8". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s8-rules`, tag `stage-8`):**
  - `app/routing/triggers.py`: `find_trigger(session, normalized, language, conv, at)` with language-specific triggers, the `after_message_id` and `window_min` rule (counted from the customer's message time), and `AMBIGUOUS` when several messages match.
  - `app/routing/decide.py`: `handle_decide` (under the conversation lock; a busy lock waits without using an attempt) and `decide`, phase A in design §9.1 order. It writes `decisions`, queued `outbound_messages`, and `send` jobs, or opens a silent handoff. Payloads: `BTN:` (target read from the owning message's current version), `MENU:HUMAN`, `MENU:LANG:<code>`, and `GET_STARTED` (setting `start_message_key`).
  - `decide` registered in `HANDLERS`, and `app.routing.decide` added to Celery's `include`.
  - `app/db/settings.py`: `get_setting` and `get_int_setting` (used by ingest too).
- **Model branch: a turn that would need the model hands off with `NO_MATCH` for now. S12 replaces this branch** (the comment in `decide()` marks the place).
- **Tests:** 837 in total, 100% coverage of `app/`. Through the webhook: T02 (Sinhala then English, Singlish, "hari" after the offer, first, late, and after another message), T04 (every attachment type, sticker, caption, text 0.5 s after an image), T13 (button send, label language, unknown and disabled payloads, typed label, language menu, Get Started), debounce (three fragments, one decision), stale, every blocker kind, human-owned, before resume, busy lock, and the lock held while deciding.
- **Found while testing:** a tapped button sent the message that owns the button, not its target, because `button_payloads` maps a payload to its owner. Decide now reads the target from the owner's current version.
- **Code review:** 9 findings. Fixed: a non-numeric deadline setting crashing every decide job, a language-menu tap opening a handoff during a pause, disabled start and target messages reported as `NO_MATCH` or `NO_VARIANT`, the "button" language reason, reuse of `resolve()` and `LANGUAGES`, and a blocker query limit. Kept by design: a button label sets the reply language when nothing else is known, because Meta shows Get Started in the user's Facebook language. Documented: no decision row for superseded fragments. The last finding (backlog entry) is this entry.
- **Decisions (defaults, not asked), recorded in design §24 (v1.8):** no decision row when nothing is decided; blockers `NO_CAP`, `BUDGET`, `LEDGER_DRIFT` hand off as `BUDGET_PAUSED`, others as `MANUAL_PAUSE`; unknown payloads and an unset start message hand off as `NO_MATCH`; a tapped label never changes the remembered language.
- **Notes for later stages:**
  - S9: the send gates must recheck `messages.status` (`MESSAGE_DISABLED`), revision, ownership, blockers, deadline, 24 h window, and `pending_attachment`; set `last_bot_message_id` and `last_bot_sent_at` on success. Profile names come from S9's `profile_fetch` handler, which must be added to Celery's `include` like decide.
  - S12: replace the final `NO_MATCH` in `decide()` with phases B and C, and check `decision.status = 'awaiting_model'` in phase C (S4 note).
  - S14: settings page needs `start_message_key`.
- **Files:** `app/routing/triggers.py`, `app/routing/decide.py`, `app/db/settings.py`, `app/intake/ingest.py`, `app/jobs/celery_app.py`, `tests/unit/test_decide.py`, `tests/unit/test_webhook.py`, `tests/integration/test_decide.py`, `Docs/technical-design.md` (v1.8), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 21. Stage S9: sending

- **Asked (2026-11-09):** "start s9" (after confirming no AI Gateway key is needed before S21). No questions were needed. Defaults are listed below.
- **Built (branch `stage/s9-sending`, tag `stage-9`):**
  - `app/meta/graph.py`: Graph client (send 10 s, profile 2 s, labels, Messenger profile; token in the header only). `app/meta/errors.py`: `classify` into ok, retryable, permanent, auth, permission, uncertain.
  - `app/sending/authorize.py`: every design §12.2 gate under the lock, rendering the current version, `dispatching` committed before the call.
  - `app/sending/dispatch.py`: `handle_send` (name lookup, authorize, Send API outside any transaction, result in a second locked transaction, then finish the job separately). Rate limits, temporary errors, permanent errors, token and permission blockers, uncertain sends.
  - `app/sending/reconcile.py`: `mark_sent`, `hand_off`, echo matching (`ob:<id>`, wired into ingest), and `resolve_dispatching_sends` every 30 s (stuck to uncertain, uncertain to `SEND_UNCERTAIN`, orphaned queued replies to `SEND_FAILED`).
  - `app/sending/profile.py`: `profile_fetch` handler, send-time lookup with one overall 2 s limit, `refresh_profiles` daily at 03:00 Colombo.
  - `app/budget/blockers.py`: `active_blocker`, `pause_reason`, `open_blocker` (decide uses them too). `app/db/settings.py`: `reply_deadline`.
  - Handlers `send` and `profile_fetch` registered; Celery includes the sending modules; beat runs the two new tasks. `GRAPH_BASE_URL` setting (tests point it at the fake Meta).
  - Tests: `tests/support/flow.py` (shared flow helpers; `test_decide.py` now uses them) and `tests/support/jobs_modes.py`.
- **Tests:** 953 in total, 100% coverage of `app/`. End to end: a signed webhook reaches the fake Meta `/me/messages` with the right text in under 10 s with the debounce, and the fake's echo comes back through a served webhook and is matched. T03 (current version, disabled, missing variant), T09 (old turn, out of order, crash after the call with and without an echo, never resent), T14 (Sinhala, Latin, emoji, digits, missing, failed, and 3 s slow names), rate limit, temporary, permanent, auth and permission errors, new message and takeover before sending, races.
- **Found while testing:** the worker test app replaced the real `profile_fetch` handler in the pytest process because a test imported it for constants. The constants moved to `tests/support/jobs_modes.py`.
- **Code review:** 10 findings. Fixed 9: 5xx with a retry code, a definite answer after the sweeper's mark, rate-limit backoff reset by lock waits, the 2 s profile limit being per phase, a per-recipient code-10 error pausing everything, a lost claim rolling back Meta's answer, a refresh erasing a stored name, orphans ending `cancelled`, and three copies of the deadline lookup. Partly fixed: the message is read once in authorize; the per-retry name check stays (one query).
- **Decisions (defaults, not asked), recorded in design §24 (v1.9):** rate limits use no attempt and stop at the reply deadline; code 10 with a subcode fails only that reply; orphaned replies go to staff; profile refresh only for customers active in 30 days; a send-time lookup failure is not retried for 30 days.
- **Notes for later stages:**
  - S10: add the review item and `LINK_SENT` effects in `reconcile.mark_sent` (the one place both the send result and the echo use). The `label_sync` handler must be in Celery's `include`.
  - S11: when a blocker opens, cancel queued replies and hand off (design §15.6); `open_blocker` is the place to call it.
  - S15: set httpx logging to WARNING (its INFO lines contain the PSID in profile URLs); alert on `META_*` blockers and `SEND_UNCERTAIN`.
- **Files:** `app/meta/graph.py`, `app/meta/errors.py`, `app/sending/`, `app/budget/`, `app/db/settings.py`, `app/routing/decide.py`, `app/intake/ingest.py`, `app/jobs/celery_app.py`, `app/config.py`, `.env.example`, `tests/conftest.py`, `tests/support/flow.py`, `tests/support/jobs_modes.py`, `tests/support/jobs_app.py`, `tests/unit/test_graph.py`, `tests/unit/test_sending.py`, `tests/unit/test_decide.py`, `tests/unit/test_jobs.py`, `tests/unit/test_webhook.py`, `tests/integration/test_sending.py`, `tests/integration/test_decide.py`, `tests/integration/test_jobs_worker.py`, `Docs/technical-design.md` (v1.9), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 22. Stage S10: label sync, review, return to bot

- **Asked (2026-11-09, finished 2026-11-10):** "starst s10", then "continue" after the usage limit. No questions were needed. Defaults are listed below.
- **Built (branch `stage/s10-labels-review`, tag `stage-10`):**
  - `app/handoff/labels.py`: `label_sync` handler (applies the latest desired value; every write guarded by sequence; a stale success forces a fresh sync; transient errors back off up to 1 h; `failed_permission` or `failed`) and `reconcile_labels` every 60 s.
  - `app/tools/labels.py sync`: maps and creates approved labels (with paging), unmaps labels gone from the Page, back-fills `HUMAN_NEEDED` for open handoffs (S4 note), and requeues permission failures.
  - `app/tools/messenger_profile.py push`: Get Started, persistent menu (`MENU:HUMAN`, `MENU:LANG:*`), ice breakers, from settings `menu_labels` and `ice_breakers`.
  - `app/review/review.py`: `create_for` (all, or a sample), `record_verdict`, `handoff_from_review` (`REVIEW_FLAGGED` under the lock).
  - `link_message` flag on message versions (migration `0003`), validated, imported, and exported. `mark_sent` now creates the review item and sets the `LINK_SENT` label and milestone once.
  - Graph `list_labels` takes a paging cursor. `tests/support/flow.py` loads every handler module, as a worker does.
- **Tests:** 1,013 in total, 100% coverage of `app/`. T05 (a handoff sends nothing; label failure keeps the handoff; return to bot answers no backlog), T06 (a delayed add never undoes a remove, an old job applies the latest value, staff labels untouched), T16 (one review item per sent reply, also after the echo; sample mode at 20% over 500; flagged review opens a handoff), the setup tools, and `LINK_SENT`.
- **Found while testing:** a test module that never imported the decide and send modules ran jobs with no handler. The flow helpers now register all handlers, as a worker does.
- **Code review (rerun after the usage limit):** 10 findings, all fixed. The important ones were two label races (overlapping jobs could leave Meta wrong while the database said `synced`, or mark a synced label failed), permission failures never retried after a fix, per-contact errors raising an admin alert, reconcile creating jobs every minute for unmapped labels, and a `LIKE` wildcard in the live-job check.
- **Decisions (defaults, not asked), recorded in design §24 (v1.10):** `link_message` as a column; a new `failed` label status for per-contact errors; the setup tool doubles as the fix-up step after an admin repairs access; default menu labels.
- **Still open:** the return-to-bot Meta routing check needs B3 on a real Page (design §24, Verify in step 1).
- **Notes for later stages:**
  - S11: when a blocker opens, cancel queued replies and hand off (design §15.6).
  - S14: the review screen uses `record_verdict` and `handoff_from_review`; the labels page shows `failed_permission` and `failed` rows; the settings page edits `menu_labels`, `ice_breakers`, `start_message_key`, `review_mode`.
  - S15: alert on `failed_permission` labels.
- **Files:** `app/handoff/labels.py`, `app/review/`, `app/tools/labels.py`, `app/tools/messenger_profile.py`, `app/tools/messages.py`, `app/sending/reconcile.py`, `app/messages/validate.py`, `app/messages/versions.py`, `app/db/models/messages.py`, `migrations/versions/0003_link_message.py`, `app/meta/graph.py`, `app/jobs/celery_app.py`, tests (`tests/unit/test_labels_review.py`, `tests/integration/test_labels_review.py`, `tests/support/flow.py`, and updates), `Docs/technical-design.md` (v1.10), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 23. Stage S11: budget and blockers

- **Asked (2026-11-10):** "lets start s11". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s11-budget-blockers`, tag `stage-11`):**
  - `app/budget/blockers.py`: `open_blocker` (audited; queues a durable `blocker_handoff` job), `resolve_blocker` (`BUDGET` and `MANUAL_PAUSE` need headroom, `NO_CAP` needs a cap; raises `CannotResolve` with a message for the admin), `active_blockers`, and `paused()`, which decide and the send gate now use. The `blocker_handoff` handler hands off every reply prepared before the blocker opened, even after a resume. Migration `0004` adds the job kind.
  - `app/budget/ledger.py`: `cost_bound`, `usage_cost`, `admit` (period row lock, blockers, cap), `settle` (confirmed, estimated, or uncertain; a Gateway budget rejection latches `BUDGET`; the call that reaches the cap latches it), `set_cap` (recorded in `cap_changes`; 0 opens `NO_CAP`; above 0 resolves it; at or below spend latches `BUDGET`).
  - `app/budget/reconcile.py`: `record_gateway_total` (releases uncertain attempts marked as included, stores the total, opens `LEDGER_DRIFT` on drift, latches `BUDGET` at the cap).
  - `app/budget/periods.py`: the current period (created when missing), `spent`, `headroom`, `full`, `at_cap`, and the `budget_period_rollover` beat task every 5 minutes.
- **Tests:** 1,112 in total, 100% coverage of `app/`. T07 (20 concurrent admissions against a cap for 3 give exactly 3; cap below, equal, and above the bound; zero cap; cap lowered under spend latches; a full budget stops rule replies at decide and at the send gate), T08 (timeout keeps the reservation; a Gateway rejection pauses; state survives a restart; rollover keeps the blocker and late settlement keeps its period; reconciliation uses the higher total, never the sum), blocker handoffs, and resume rules. The flow test cleanup now restores budget periods and removes every audit and budget row a test adds, and gives tests a $1,000 cap.
- **Code review:** 10 findings. Fixed 7: a shadow budget rejection or missing price paused live replies; a quick resume let replies prepared before the pause be sent; the BUD-05 rule "spend plus reservations at the cap stops every reply" was missing (design §15.6 had only blockers); released attempts caused false drift; an insert on every admission; a duplicate unsent-status list. Skipped 2: sharing `_hand_off_once` (it marks the reply `failed`, so it is a different step) and one shared audit helper for four modules (outside this stage). Docs: done at the gate.
- **Decisions (defaults, not asked), recorded in design §24 (v1.11):** a durable job instead of a plain Celery task for the blocker handoff; shadow attempts use only the evaluation key's Gateway budget; a missing price opens `LEDGER_DRIFT`; a cap of 0 stops replies even without the `NO_CAP` row; the drift range allows for unknown costs; no `BUDGET` latch for a period that has ended.
- **Notes for later stages:**
  - S12: call `admit(session, decision_id, purpose)` in phase A (set `decision_id` once the decision exists) and commit before the call; set `dispatched_at`; `settle(session, attempt_id, outcome, cost_micro, tokens_in, tokens_out)` in phase C, then check `paused()`. Add a `model_prices` row for `AI_PRICE_VERSION` before any model call, or live admission opens `LEDGER_DRIFT`.
  - S14: the Spend screen uses `set_cap`, `record_gateway_total` (with the uncertain attempts to release), pause through `open_blocker(session, "MANUAL_PAUSE", details, user_id)`, and resume through `resolve_blocker`, showing `CannotResolve` messages.
  - S15: alert on any blocker (`blocker_active`) and on `budget_near_cap`.
  - Even in `rules_only` mode, an admin must set a cap above 0 before replies go out.
- **Files:** `app/budget/`, `app/routing/decide.py`, `app/sending/authorize.py`, `app/db/models/jobs.py`, `app/jobs/celery_app.py`, `migrations/versions/0004_blocker_handoff_job.py`, `tests/unit/test_budget.py`, `tests/integration/test_budget.py`, `tests/support/flow.py`, `tests/unit/test_jobs.py`, `Docs/technical-design.md` (v1.11), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 24. Stage S12: model selection

- **Asked (2026-11-10):** "starst s12", then "after you finish s12, start s13". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s12-model-selection`, tag `stage-12`):**
  - `app/routing/model_client.py`: the Gateway call (strict schema with the candidate keys plus `HANDOFF`, temperature 0, 8 s in total, no retries, one shared client), response parsing (usage, cost in micro-USD rounded up, `invalid` for anything unexpected), versioned system prompt.
  - `app/routing/context.py`: candidates (enabled, model-available, with text), up to 4 earlier turns (customer text redacted, bot turns as keys, no staff text), dropped from the oldest end to fit the input limit.
  - `app/routing/acceptance.py`: the §10.4 rules (`judge`, `unsendable`), shared by live and shadow.
  - `app/routing/decide.py`: phase A admits and records `awaiting_model`; phase B calls with no lock; phase C settles, then acts under the lock (superseded, cancelled, paused, rejected, or queued). Recovery never calls twice. `resolve_stuck_model_turns` beat task.
  - `app/routing/shadow.py`: shadow mode hands off `NO_MATCH`, then a maintenance task writes `eval.results` with the evaluation key.
  - `MODE=shadow` needs `AI_GATEWAY_KEY_EVAL`; `call_after_commit` in `app/jobs/tasks.py`.
- **Tests:** 1,212 in total, 100% line coverage of `app/`. T03 model cases (out-of-list key, `HANDOFF`, weak, malformed, injection text, rejected, timeout, no variant, unclear language), no name, phone, email, PSID, or page id in the Gateway request, a newer turn, a blocker, a staff takeover, or a message change during the call, the cap reached by the call, no budget, missing price, recovery after a lost worker (before and after settling), the stuck sweep, context trimming, and shadow isolation (live tables unchanged).
- **Code review:** 10 findings. Fixed 9: the model's language overrode a menu choice or clear detection; the estimate ignored the schema's key list; a stuck `awaiting_model` turn was never handed off; a queued call could still be sent after its timeout; a redelivered shadow task paid twice; a refused connection kept an uncertain reservation; duplicate token defaults; no shared HTTP client; no unit tests for `acceptance`. Skipped 1: reusing the decision id in shadow mode (one small query).
- **Decisions (defaults, not asked), recorded in design §24 (v1.12):** see the S12 row there. The main ones: phase C waits for the lock; recovery hands off as `MODEL_TIMEOUT`; a clear or menu language beats the model's; no connection costs nothing.
- **Notes for later stages:**
  - S14: show `MODEL_*` decision reasons and suitability on the conversation and review pages; the Spend screen lists uncertain attempts for release.
  - S15: the shadow task shares the maintenance queue with `sweep_jobs`; give shadow its own worker slot if shadow volume delays sweeps.
  - S17/S21: check the token estimate against real billing, especially for Sinhala script; verify `usage.cost` and the tag field (design §24, Verify in step 4).
- **Files:** `app/routing/model_client.py`, `app/routing/context.py`, `app/routing/acceptance.py`, `app/routing/shadow.py`, `app/routing/decide.py`, `app/jobs/tasks.py`, `app/jobs/celery_app.py`, `app/config.py`, `tests/unit/test_model.py`, `tests/integration/test_model.py`, `tests/unit/test_config.py`, `tests/unit/test_jobs.py`, `Docs/technical-design.md` (v1.12), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 25. Stage S13: dashboard foundation

- **Asked (2026-11-10):** "after you finish s12, start s13". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s13-dashboard-foundation`, tag `stage-13`):**
  - `app/dashboard/main.py`: the dashboard app (no API docs), static files, login and logout, a signed-in home page, and a redirect to `/login` (or `HX-Redirect` for HTMX) without a session.
  - `app/dashboard/auth.py`: Argon2id, SHA-256 session tokens, 12 h idle and 7 day absolute expiry, rate limits per email (5) and IP (20) per 15 minutes, `require(role)` with the `Rep` and `Admin` parameter types.
  - `app/dashboard/csrf.py`: per-session token in forms and the `X-CSRF-Token` header, constant-time compare; `Origin` check on login.
  - `app/dashboard/users.py` and `templates/users.html`: add users, change role, deactivate, activate, reset password; all audited.
  - `app/tools/users.py create-admin`; `templates/` (base layout with navigation by role), `static/app.css`, vendored HTMX 2.0.4.
  - Compose: `dashboard` (no published port) and `caddy`; `deploy/Caddyfile` with `tls internal` and the security headers.
- **Tests:** 1,290 in total, 100% coverage of `app/`. Every route except `/login` redirects without a session, a wrong or missing CSRF token gives 403, a rep gets 403 on admin routes, the login limits (also with 10 parallel guesses), cookie flags, idle and absolute expiry, escaping of a malicious name, account changes and their audit rows, the last-admin rule, deadlock-free concurrent admin changes, a login during a password reset, and the `create-admin` tool.
- **Checked by hand:** built the image and started `dashboard` and `caddy` on this Mac. `https://localhost/login` served through Caddy, a test admin made with the real `create-admin` tool signed in, all security headers were present, and `/healthz` gave 404. The test admin was then deleted from the dev database. Caddy listens on `127.0.0.1:443` only.
- **Code review:** 10 findings. Fixed 9: parallel guesses passing the login limit, a deadlock between two admins, a login undoing a password reset, `create-admin` needing arguments the install guide does not give, a duplicate email giving a 500, a wrong message for a too-long password, a write on every request, hashing at import, and the missing loopback binding. Skipped 1: one shared audit helper for the five modules that write audit rows (a separate cleanup).
- **Decisions (defaults, not asked), recorded in design §24 (v1.13):** see the S13 row there.
- **Notes for later stages:**
  - S14: put new pages behind `Rep` or `Admin`, add them to the navigation in `base.html`, and use `hx-headers` (already on `<body>`) for HTMX posts. Replace the home page with the Overview.
  - S15/S16: purge expired `sessions` and old `login_attempts` (`purge_expired`); add `/healthz` to the dashboard.
  - The running dev `dashboard` container still has the image from before the review fixes; `docker compose up -d --build dashboard` refreshes it.
- **Files:** `app/dashboard/`, `app/tools/users.py`, `deploy/Caddyfile`, `docker-compose.yml`, `tests/unit/test_dashboard.py`, `tests/integration/test_dashboard.py`, `Docs/technical-design.md` (v1.13), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 26. Stage S14: dashboard screens

- **Asked (2026-11-10):** "start s14". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s14-dashboard-screens`, tag `stage-14`):**
  - **Overview** (`/`): the design §16.4 metrics (new conversations, customer messages and conversations, auto-replies, automation rate, first reply by the bot, handoffs by reason, claim and resolve times, review quality, languages, ads, milestones) with date, language, ad, and outcome filters; the health strip; alert and blocker banners.
  - **Human queue** (`/queue`, refreshes every 10 s) with reason and owner filters, waiting time, reply window left, claim, resolve, return. **Conversations**: search by reference or name, and a full timeline (customer text, attachments, taps, bot replies with key, version, and text, staff replies, decisions with reasons and language, handoffs, milestones, labels), milestone recording, name refresh, the partial-history note.
  - **Review queue** (`/reviews`): oldest first, filters by message, language, path, and verdict, earlier turns, verdict buttons with a note, one-action handoff, backlog and oldest age.
  - **Predefined messages**: list with status, version, last edit, sends, and review counts; editor for three variants, no-name versions, buttons, triggers, description, and flags, with live checks; preview with and without a name; enable, disable, archive; version history with a diff. Reps read only.
  - **Spend and controls**: the BUD-02 values (confirmed, estimated, pending, available, Gateway total with time), automation state, near-cap warning, blockers with advice and resolve, cap, pause and resume, Gateway total with uncertain calls to release, reconciliation and cap history, calls and cost by day, model, and outcome, review mode.
  - **Settings** (admins): sensitive terms, link domains, review mode, thresholds, label status with Sync labels, Messenger menu and ice breakers with Push to Meta, start message, active hours. Every change is audited.
  - `app/tools/demo.py seed|clear` (development only); `claim_handoff`; model attempts record `dispatched_at`.
- **Tests:** 1,416 in total, 100% coverage of `app/`. One integration test per page for render, main actions, and roles; the message editor round trip (create, error, live check, fix, save, enable, preview, second version and diff, disable, archive); every route needs a session (the test now also sees routes of included routers, which it missed before, `/users` included).
- **Checked by hand:** rebuilt the dashboard on this Mac, made a temporary admin and demo data with the real tools, and opened all 20 screens and assets through Caddy (`https://localhost`): every one answered 200 with the demo data showing. A claim with the CSRF token worked and one without was refused (403). Then the demo data, the admin, and the demo link domain were removed; the dev database is empty again.
- **Code review:** 10 findings, all fixed: refresh name did nothing for recent lookups; async routes blocked the event loop on database locks; claim could silently take a colleague's case; stale clicks looked successful; domain removal ignored case and other covering domains; a negative "oldest job" age; Unicode digits caused 500s; one query per review item; the whole settings view built to check a topic; a hardcoded time zone. Also replaced a deprecated SQLAlchemy array call.
- **Decisions (defaults, not asked), recorded in design §24 (v1.14):** see the S14 row there.
- **Notes for later stages:**
  - S15: alert rules read the same tables the health strip shows; `alerts` rows appear as banners on the Overview automatically.
  - S16: record a `backup` heartbeat after each successful backup, so the Overview shows the last one; purge expired sessions and login attempts.
  - A shared audit helper now exists in `app/dashboard/common.py`; older modules still have their own copies.
- **Files:** `app/dashboard/` (overview, queue, conversations, reviews, messages_ui, spend, settings_ui, common, templating, templates, CSS), `app/handoff/handoff.py`, `app/budget/ledger.py`, `app/tools/demo.py`, `tests/integration/test_screens.py`, `tests/integration/test_dashboard.py`, `tests/unit/test_screens.py`, `Docs/technical-design.md` (v1.14), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 27. Stage S15: logging, alerts, watchdog

- **Asked (2026-11-10):** "then start s15". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s15-logging-alerts`, tag `stage-15`):**
  - `app/logging.py`: JSON logs for every process (both app lifespans and Celery's `setup_logging` signal). The scrub drops customer and secret keys at any depth and redacts tokens, phone numbers, PSIDs, and PostgreSQL `DETAIL:` lines. httpx, httpcore, uvicorn access logs, and SQLAlchemy are set to `WARNING`. The database engine now hides SQL parameters in errors.
  - `app/alerts/health.py`: the ten §17.3 rules. Each returns a short summary (counts, ages, codes only) or nothing.
  - `app/alerts/telegram.py`: `send(text)`. Errors never show the URL, which holds the bot token. Without a token and chat id it sends nothing (development).
  - `app/alerts/evaluate.py`: the `evaluate_alerts` beat task (every 60 s). It notifies Telegram when an alert starts, every 30 minutes while it fires, and when it clears, and retries undelivered notices. Firing rows show as the Overview banner.
  - `app/alerts/watchdog.py`: a 60 s loop in the dashboard. It writes its own heartbeat, checks beat, workers, and the reply queue, and tells Telegram directly if the database is unreachable for two checks in a row.
  - `app/display.py`: `local` and `age`, now shared by the dashboard and the alerts.
- **Tests:** 1,482 in total, 100% coverage of `app/`. Each rule fires and clears against PostgreSQL; notification cadence, retries, and quiet resolves through the fake Telegram; the watchdog catches a stale beat and its recovery; database-down handling; a full webhook, decide, and send run with JSON logging at DEBUG (a named reply, a Meta rejection, a failed profile lookup, a handoff), checked for names, texts, PSIDs, a phone number, and tokens in every line.
- **Code review:** 10 findings. Fixed 7: PSIDs and phone numbers at the end of a sentence were not redacted; nested `extra` values and numbers skipped the scrub; UUIDs (task ids) were redacted; a failed resolved notice was never retried; the watchdog sent resolved notices for alerts nobody saw and paged on one slow connection; `webhook_silent` scanned every event; the alerts imported dashboard code. Deferred 2: worker heartbeat rows keyed by container hostname (S18 sets fixed hostnames, now in the plan), and a Telegram send inside the alert transaction (at worst one repeated message). The tenth was this backlog entry.
- **Also found while testing:** PostgreSQL error details quote whole rows, so `DETAIL:` lines are blanked. SQLAlchemy echoes every SQL statement when the root logger is at INFO, so it is set to `WARNING`.
- **Decisions (defaults, not asked), recorded in design §24 (v1.15):** see the S15 row there.
- **Notes for later stages:**
  - S16: write a `backup` heartbeat after each successful backup. Until then, `backup_failed` fires ("No successful backup recorded").
  - S18: fixed `hostname` per worker service; workers and beat need the `egress` network for Telegram; `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are required in prod already.
- **Files:** `app/logging.py`, `app/display.py`, `app/alerts/` (health, telegram, evaluate, watchdog), `app/dashboard/{main,templating,overview,spend}.py`, `app/webhook/main.py`, `app/jobs/celery_app.py`, `app/db/session.py`, `app/config.py`, `.env.example`, `tests/unit/test_alerts.py`, `tests/unit/test_display.py`, `tests/integration/test_alerts.py`, `tests/integration/test_logging.py`, `tests/unit/test_jobs.py`, `tests/unit/test_screens.py`, `Docs/technical-design.md` (v1.15), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 28. Stage S16: ops tooling

- **Asked (2026-11-10):** "starst s16". No questions were needed. Defaults are listed below.
- **Built (branch `stage/s16-ops-tooling`, tag `stage-16`):**
  - **Backups** (`app/ops/backup.py`): the nightly `backup_database` task (02:00 Colombo) pipes `pg_dump` into `age`, so no plain dump touches the disk. The password never appears in process arguments. A good backup writes the `backup` heartbeat and rotates (14 daily, 8 weekly). `python -m app.ops.backup` makes one by hand (`-manual`); upgrades make `-pre-upgrade` ones; labelled backups are never rotated out.
  - **Restore** (`app/tools/restore.py`): `load` restores a backup in one transaction (empties the schemas, decrypts, restores; any error leaves the database unchanged). `mark` opens `RESTORED` and turns in-flight sends into uncertain ones, which staff then check.
  - **Purge and deletion** (`app/ops/purge.py`): the nightly `purge_expired` task (04:00 Colombo) removes expired sessions and old login attempts, and nulls old customer text only once the owner sets `retention_days_text`. **Delete customer data** on the conversation page (admins, with a confirm box, audited) nulls the name, texts, reply texts, referral details, staff evidence, and review notes, and keeps all counts.
  - **Health and release:** `GET /healthz` on the dashboard; `python -m app.ops.smoke`; `make release`; `scripts/upgrade.sh` and `scripts/upgrade.ps1` (back up, switch tag, rebuild, smoke check, roll back on failure).
  - **`Docs/runbook.md`** for the operator: daily checks, host settings for Windows and macOS, install, backups and a quarterly test restore, restore, upgrade, after a power cut, every alert, and changing each secret.
- **Tests:** 1,539 in total, 100% coverage of `app/`. The drill runs the real `pg_dump`, `age`, and `pg_restore` in the app image: back up, decrypt with a test key, restore into a fresh database twice (the second over a leftover table, which disappears), then `mark` blocks automation. Purge and retention, delete customer data (roles, confirm, counts kept, audit), restore `mark`, `/healthz` states, backup pipe and failures with stand-in programs, rotation, smoke, and `upgrade.sh` in six cases with stand-in git and docker.
- **Checked by hand on this Mac:** the runbook's own commands on the dev stack: create a backup key, back up, test restore into a scratch database, then a full restore (stop, load, migrate, mark, start). A row added after the backup was gone, `RESTORED` blocked automation, and the smoke check passed. `upgrade.sh` refused an unknown tag and stopped at the backup step when no key was set. `upgrade.ps1` was checked in a PowerShell container with stand-ins (failed backup, success, rollback). Afterwards the dev database was back to its earlier state (only `NO_CAP`), and the drill key and backup were deleted.
- **Found by the drill:** the image's `pg_restore` 17 sends a setting the PostgreSQL 16 server rejects. `restore load` works around it. Moving the server to 17 is in `futurework.md` for you to decide.
- **Code review:** 10 findings. Fixed 9: PowerShell treated a failed step that printed text as a success; a failed rollback in `upgrade.sh` ended without its message; a rollback could never start after a new migration (now it skips `migrate`, and `/healthz` accepts a newer schema); a deleted name came back through the profile refresh; restoring an older backup left newer tables behind; `/healthz` gave a 500 before the first migration; the nightly backup rotated out the pre-upgrade backup; staff evidence and review notes survived deletion; one slow smoke check starved the next. The tenth (PostgreSQL 17 client against a 16 server) is a decision for you, see above.
- **Also fixed while testing:** SQLAlchemy's `URL.set(password=None)` keeps the password, so `pg_dump` would have shown it in the process list. A new URL is built instead.
- **Decisions (defaults, not asked), recorded in design §24 (v1.16):** see the S16 row there.
- **Notes for later stages:** S18 mounts `./backups` on the worker that runs `backup_database`, and runs the full stack's smoke check. Until then, one-off ops commands run in the `migrate` container.
- **Files:** `app/ops/` (backup, purge, smoke), `app/tools/restore.py`, `app/dashboard/{main,conversations}.py`, `app/dashboard/templates/conversation.html`, `app/jobs/celery_app.py`, `app/config.py`, `docker-compose.yml`, `.env.example`, `Makefile`, `scripts/upgrade.sh`, `scripts/upgrade.ps1`, `Docs/runbook.md`, `tests/unit/test_ops.py`, `tests/unit/test_upgrade_script.py`, `tests/integration/test_ops.py`, `tests/support/rows.py`, `tests/integration/{test_alerts,test_dashboard,test_screens}.py`, `tests/unit/test_jobs.py`, `Docs/technical-design.md` (v1.16), `Docs/implementation-plan.md`, `CLAUDE.md`, `futurework.md`, `backlog.md`.

---

### 29. PostgreSQL 17

- **Asked (2026-11-10):** "do it", answering the S16 question: move the database server from PostgreSQL 16 to 17 before go-live.
- **Changed (branch `chore/postgres-17`):** `postgres:17` in `docker-compose.yml` and `docker-compose.test.yml`. `restore load` no longer filters `SET transaction_timeout`; it keeps its one-transaction pipeline, which empties the schemas first and never commits half a backup. Dockerfile comment updated.
- **Dev database moved** with the S16 tools: a labelled backup, a new `pgdata` volume, `restore load`, then the stack restarted. Before and after: the same counts of settings, messages, users, audit rows, blockers, and labels, at migration `0004`, now on PostgreSQL 17.11. The smoke check passed. The move's key and backup were deleted afterwards.
- **Tests:** `make ci` on a PostgreSQL 17 test stack, including the backup-and-restore drill with the real tools.
- **Decisions:** removed from `futurework.md`. Design v1.17 (§3, §4, and a §24 row).
- **Files:** `docker-compose.yml`, `docker-compose.test.yml`, `Dockerfile`, `app/tools/restore.py`, `tests/unit/test_ops.py`, `tests/integration/test_smoke.py`, `Docs/technical-design.md`, `CLAUDE.md`, `futurework.md`, `backlog.md`.

---

### 30. Stage S17 (in progress) and B2 drafts

- **Asked (2026-11-10):** "do it and start s17". Answers to two questions: pre-labels are made **locally** (Claude reads no turn text, only counts), and **B2 drafts come first**, so labels and the rules baseline use real message keys.
- **Built so far (branch `stage/s17-eval-tooling`):**
  - `eval/prepare.py` (standard library, runs with `python -I`): export to anonymized turns in git-ignored `eval/data/turns.jsonl`. Encoding fixed, names, phones (also when glued to a word), emails, and links masked, Facebook notices dropped, a stable secret thread id, a 50/50 split by thread, the opener tagged. Real export: 2,857 threads, 8,148 turns, 4,000 held out, 2,951 opener turns, 456 media turns. No phone-length digit runs, emails, or links remain (counted).
  - `app/evaluation/labels.py`: a balanced sample (openers and media capped at 1 in 10, the rest spread over languages) as an Excel-friendly CSV with local pre-labels (language; handoff for media and sensitive terms), and an all-or-nothing import into `eval.cases`.
  - `app/evaluation/run_eval.py`: the real `decide` in a new evaluation mode, per case in a rolled-back transaction (nothing kept in live tables); the model through the evaluation key. `app/evaluation/report.py`: HTML and CSV with the EVAL-02 metrics by language and opener, with counts.
  - Migration 0005: `eval.cases.attachment_types`, and `synthetic` as a case source.
  - `app/tools/sensitive.py`: replaces the sensitive-term list from YAML (audited).
- **B2 drafts (awaiting approval):** `seed/messages.yaml` (OPENER_ANSWER, OFFER_LINK, SEND_LINK, REGISTRATION_STEPS in si, si-Latn, and en, with names, buttons, and triggers from the most repeated customer phrases) and `seed/sensitive_terms.yaml`. Drawn from counts only (Page replies and customer phrases seen in 10 or more threads).
  - **Found:** the first sensitive-term seed had the bare word for money. It matched 3,145 of 7,745 customer text turns, including the ad's opening question, so every new customer would have gone to staff. The draft list uses money-in and money-out phrases instead.
  - **Kept out on purpose:** money-making claims, deposits, top-ups, bank details, bonuses, and winnings (MSG-CAT-03 and the product-neutral rule). Those go to staff. WhatsApp choices go to staff.
  - **Open:** the real download link (placeholder `app.example.com`), every translation, and the tone, for the client to approve.
- **Next:** after approval: import the seeds into the dev database, export the label CSV for the fluent reviewer, add synthetic edge cases (injection, payment, language switches, media with captions) with a known previous message, run the rules baseline (17.5), then the stage gate.
- **Tests:** 1,573 in total, 100% coverage of `app/` and `eval/`.

---

### 31. Stage S17 done, B2 accepted as working drafts

- **Asked (2026-11-10):** keep "send money questions to staff" as a setting in `.env`; use a dummy link for now (messages are editable anytime; the owner checks the Sinhala later); and always explain things simply in chat (saved to memory and CLAUDE.md).
- **Changed:** `MONEY_MENTIONS_TO_STAFF` (default `false`): when `true`, any message that mentions money goes to staff, including the ad's opening question. B2 seed files marked as working drafts with a dummy link, and shipped in the image with install steps in the runbook. `eval/page_keys.yaml` maps the Page's usual wording to message keys, so follow-up triggers work on old chats.
- **Rules baseline (17.5)**, run on the throwaway test database with the four draft messages and the new term list, over all 8,148 turns, automatic labels:
  - Answered by the bot: 43.5% overall. The opening question: 100% (2,951). Everything else: 11.4%.
  - By language: Sinhala 67.0% (of 4,840), Singlish 10.4% (of 2,865), English 0% (of 88), unclear 0% (of 355).
  - Required handoffs (media, money in or out, asking for a person) handed off: 100% (631).
  - Staff got: no matching rule 3,960, media 456, money and other sensitive topics 170, asking for a person 5, unclear language 16.
  - Wrong language 0% and precision not measured: the labels come from the same detectors, and no acceptable keys are labeled yet. A fluent review of `eval/data/labels.csv` makes these real; language thresholds are tuned on the `tune` split after that (in `futurework.md`).
  - Speed: 21 ms typical, 44 ms slow (95th percentile) per decision.
- **Code review:** 10 findings. Fixed 8: money words now come before "ask for a person" words; a failed model call is counted apart and a spent evaluation budget stops the run; a broken case is recorded and the run continues; model calls and unknown costs are counted correctly; the latency percentile was one place too high; everyday words in names (Ok, Sri) are no longer masked; unit tests for the evaluation helpers; one shared term length limit. Two noted for S21 in design §24 (how the model sees an earlier Page reply; the model call inside the case's transaction).
- **Tests:** unit tests for sampling, pre-labels, report math, page wording, the money switch, and short name pieces; integration tests for broken cases and a spent budget.
- **Files:** `app/routing/sensitive.py`, `app/config.py`, `.env.example`, `app/evaluation/`, `eval/prepare.py`, `eval/page_keys.yaml`, `seed/`, `Dockerfile`, `.dockerignore`, `tests/unit/test_evaluation.py`, `tests/unit/test_prepare.py`, `tests/integration/{test_evaluation,test_sensitive}.py`, `Docs/technical-design.md` (v1.18), `Docs/runbook.md`, `Docs/implementation-plan.md`, `CLAUDE.md`, `futurework.md`, `backlog.md`.

---

### 32. Stage S18: full stack and hardening

- **Asked (2026-11-10):** "start next".
- **Built (branch `stage/s18-full-stack`, tag `stage-18`):**
  - Compose: every service (two workers, beat, health checks, the edge network). Workers have fixed names, so their heartbeats survive rebuilds. The tunnel waits for B1.
  - Acceptance tests T01–T16 against the whole app running in Compose with fake Meta, AI Gateway, and Telegram (`make acceptance`); T17 chaos (`scripts/chaos.sh`): a worker killed mid-work, Redis flushed, PostgreSQL paused. Every customer got exactly one reply or went to staff.
  - Load (`scripts/load.py`): 135 new customers a minute (three times the busiest minute of the export). Webhook p95 45 ms; reply p95 1.56 s (target 10 s).
  - `scripts/security_check.sh`: only Caddy's 443 is published, the backend has no internet, the webhook has no other routes, no password in container environments or logs. All pass on the dev stack.
  - `README.md`.
- **Bug found by the load test and fixed:** every reply waited up to 10 extra seconds. The webhook sent the decide job to the workers before it was due (the 1.5 s debounce); the worker dropped it and it waited for the 10-second sweep. Reply p95 went from 11.1 s to 1.56 s. Fixed where the job is sent, and in the worker for any job that arrives early.
- **Code review (whole codebase and S18):** 10 findings, all fixed: the port check counted unpublished ports; the stack's workers kept running after acceptance and could race later tests; T01's "nothing stored" check could not fail; the early-job root cause; the chaos timeout; quoted tokens; an isolation check that passed when it could not run; macOS bash with an empty list; load latency measured from the wrong moment; publishing a job id of None.
- **Tests:** acceptance (16) and chaos (1) on the full stack; new integration tests for the early-job and None publish paths.
- **Files:** `docker-compose.yml`, `docker-compose.test.yml`, `Makefile`, `app/intake/ingest.py`, `app/jobs/tasks.py`, `tests/acceptance/`, `tests/integration/{test_webhook,test_claims}.py`, `scripts/{chaos.sh,load.py,security_check.sh}`, `README.md`, `Docs/technical-design.md` (v1.19), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 33. B1: account setup (in progress)

- **Asked (2026-11-11):** "now i want to start B1 ... give me exact step by step details". Then "can we do this without the domain?"
- **Done (values only in `.env`, never in chat or git):**
  - B1.1: test Meta app "Temp ETA Support Bot" (development mode), filed under the user's own business portfolio for now. The real ETA Page will use a separate app under the client's portfolio.
  - B1.2: test Page "ETA Support Test" connected. Page token checked with Meta: type Page, never expires (data access renews within 90 days), scopes `pages_messaging` and `public_profile`. Three other Pages of the portfolio are listed on the app and cannot be removed there; they get no token and no subscription.
  - B1.3: verify token set.
  - B1.6: Telegram bot `@eta_support_alerts_bot` in the private group "ETA Alerts"; chat ID saved; a test message arrived. If the group is upgraded (for example by adding an admin), its ID changes and must be updated.
  - B1.9: `age` key pair made with the app image (`age-keygen`); a lock-and-unlock test passed; the public key is in `.env`; the user stored the private key off the computer, and the file was deleted.
- **Decision (user):** no domain yet. B1.5 is replaced for testing by a Cloudflare quick tunnel (random `trycloudflare.com` address, no account), which Claude starts in B3. A domain and the named tunnel are needed before S20 (`futurework.md`).
- **For B3:** label and Messenger profile calls need `pages_manage_metadata` on the token; add it then.
- **Still to do:** B1.4 (business verification, on the client's portfolio); B1.7 Vercel (by S21); B1.8 host (by S20); a domain (by S20). Lock the bot with BotFather `/setjoingroups` → Disable.
- **Files:** `backlog.md`, `futurework.md`.

---

### 34. B3: Meta feasibility on the test Page

- **Asked (2026-11-11):** "start b3".
- **So far:**
  - Graph API version pinned: `GRAPH_API_VERSION=v27.0` (the newest; v28.0 does not exist yet).
  - Quick tunnel: `cloudflared` 2025.11.1 in a container on the `edge` network (`tunnel --url http://webhook:8001`). Through it, the webhook answers the challenge, and every other path is 404.
  - App webhook registered by API (`POST /{app-id}/subscriptions`, object `page`, the four fields of design §7.2); the user subscribed the test Page to the same four fields in the dashboard.
  - Findings: `/me` on a Page token needs `pages_read_engagement`; `subscribed_apps` needs `pages_manage_metadata`; the label API answers code 2, subcode 2018344 ("Privacy ToS not accepted") until the Page accepts the contact terms, and `app.meta.errors` would call that a per-contact failure (to fix in B3 step 4). `GET /me/messenger_profile` works with `pages_messaging` alone.
  - Dev bot set up: admin user, the four seed messages (disabled), and the 125 sensitive terms imported.
- **Fixed (branch `fix/login-referrer-policy`, design v1.20):** the first real browser login was refused ("Cross-site login refused"). With `Referrer-Policy: no-referrer`, browsers send `Origin: null` on the login form post. Caddy now sends `same-origin`.
- **Then (branch `stage/b3-meta-feasibility`, tag `stage-b3`):** the tester messaged the test Page from their own account. Opener → reply with the first name in Singlish → both buttons worked; a staff reply in Business Suite opened a silent handoff; return to bot made the bot reply again. Labels: the Page accepted the label terms by adding a label in Business Suite; the token got `pages_manage_metadata`, `pages_read_engagement`, and `pages_show_list` (approved through the Graph API Explorer, then generated again); bot labels are visible in Business Suite. All ten B3 items are in `Docs/meta-feasibility.md`: eight proven, the deep link does not exist (fallback kept), and ad referral plus live error codes wait for S20 (`futurework.md`).
- **Fixed:** `make ci` once failed T01 with "Server disconnected": the test stack's webhook and dashboard had no health checks, so `up --wait` returned before they listened (the dev stack was busy at the same time). They now have the same checks as `docker-compose.yml`.
- **Code:** `app.meta.errors` names the label-terms error (code 2, subcode 2018344) `label_terms_not_accepted`, an admin permission outcome; unit tests added. `.env.example` pins `v27.0`.
- **Files:** `deploy/Caddyfile`, `app/meta/errors.py`, `tests/unit/test_dashboard.py`, `tests/unit/test_graph.py`, `.env.example`, `docker-compose.test.yml`, `Docs/meta-feasibility.md` (new), `Docs/technical-design.md` (v1.21), `Docs/implementation-plan.md`, `CLAUDE.md`, `futurework.md`, `backlog.md`.

---

### 35. The client's message templates

- **Asked (2026-11-11):** the user shared the client's Sinhala and Singlish message templates. "Are these going to be fine?" Claude advised keeping the money questions with staff. The user: "none of these are directly related to money, they are just instructions. I want our system to be able to send these messages as well."
- **Decisions (user):** "How-to only": the bot answers how-to questions about money; problems (money sent but not received, a receipt that will not upload) go to staff. Bonus: "Bot sends it", although Claude flagged Meta's rules on promotions for real-money games as a risk to App Review and the Page.
- **Changed (branch `chore/client-message-templates`):**
  - `seed/messages.yaml`: 17 messages from the templates (was 4). New messages are the WhatsApp number, the registration video, video help, registration done, how to deposit, where the bank details are, the receipt upload, the games list, how to withdraw, the promo code, the minimum amount, the bonus, and where the code goes. Every customer question in the templates is a trigger, with buttons linking the steps. The real link is `https://www.etaplay.com`; the video is on `youtube.com`. Zero-width spaces were removed and English spellings fixed. Claude wrote the English versions and filled gaps in the Singlish (the templates repeat the Sinhala opener there).
  - `seed/sensitive_terms.yaml`: the deposit, withdrawal, and payment topics are replaced by `payment_problem`. Without this, "deposit karanne kohomada" would have gone to staff before its trigger.
  - Model prompt (`2026-11-11.1`): hand off payment *problems*, not every payment question.
  - Tests: the seed term test checks problems and how-to questions; a new test checks that no seeded trigger contains a sensitive term; the seed import test counts the file's messages.
  - Requirements v2.3 (§4.1 step 4, MSG-CAT-03, §13), design v1.22 (§10.2, §24), `CLAUDE.md`, `futurework.md`.
- **For the user:**
  - The templates show a bank-details screenshot. Messages are text only, so the bot says where the button is instead; check that the button is really called "Deposit".
  - One template gives the WhatsApp number as `075531893`, which is one digit short; `0755318931` is used everywhere.
- **Files:** `seed/messages.yaml`, `seed/sensitive_terms.yaml`, `app/routing/model_client.py`, `tests/unit/test_sensitive_tool.py`, `tests/integration/test_seed_files.py`, `Docs/messenger-support-v1-requirements.md` (v2.3), `Docs/technical-design.md` (v1.22), `CLAUDE.md`, `futurework.md`, `backlog.md`.

---

### 36. The client's exact text

- **Asked (2026-11-11):** "did you use exact text as this document or did you change or fix any spelling mistakes?" Claude listed every change. The user: "don't change any characters. just keep them as in the file."
- **Changed (branch `chore/exact-client-text`):**
  - `seed/messages.yaml` rebuilt by a script from the template file. The si and si-Latn answers are the client's exact characters: spelling, short forms, spacing, line breaks, and the stray zero-width spaces. A check found all 31 identical to the file. Only the image marker ` [Screenshot.jpg]` is left out (messages are text only). No `{first_name}` (the templates have none). `REGISTRATION_STEPS` and the "I have the link" button are gone (not in the templates). Each customer question in the templates is also a trigger. The English versions stay as Claude's drafts, without the name.
  - Links: `www.etaplay.com` is kept as written. The validator now accepts a host without `https://` when its domain is on the allowed list, and still rejects other bare hosts. Unit tests updated.
  - The Settings check that refuses to delete a domain still in use now reads links written without https too (found in code review); integration test added.
  - Design v1.23 (§11.1, §24).
- **For the user:** the client's Singlish section has no answer for "where do I put the code", so a Singlish customer asking that goes to staff. The dev bot's old `REGISTRATION_STEPS` message should be disabled in the dashboard.
- **Files:** `seed/messages.yaml`, `app/messages/validate.py`, `app/dashboard/settings_ui.py`, `tests/unit/test_messages.py`, `tests/integration/test_seed_files.py`, `tests/integration/test_screens.py`, `Docs/technical-design.md` (v1.23), `backlog.md`.

---

### 37. Stage S19: end to end on the test Page

- **Asked (2026-11-11):** "start s19".
- **Setup:** the B3 setup (quick tunnel, rules only, $5 cap) with the client's 16 messages enabled. The tester used their own Facebook account; Claude watched each event, decision, and send in the database.
- **Scripted session, all passed:**
  - Part 1: opener → buttons (WhatsApp number; Messenger → link offer) → `hari` → link → "Register wenna therenne na" → video → "Video balanna ba ne" → browser tip → "Hari register una" → Deposit karanna → Bank details → "how to withdraw" (English reply) → bonus → where's the code box. Every reply was the right message in the client's exact text, 3–4 s after the customer sent.
  - Part 2: a money problem ("salli damma thama watune na ne"), an image, and "admin ekka katha karanna" each handed off silently with the right reason; messages during a handoff got no reply; a staff reply in Business Suite added `STAFF_TAKEOVER`; return to bot worked; the `LINK_SENT` label synced.
  - Part 3: 20 review verdicts; a disabled message handed off as `NO_MATCH`; Pause all automation handed off as `MANUAL_PAUSE`; Resume worked.
  - Alerts: with `worker-fast` stopped, `worker_down` reached Telegram 2 min 43 s later and its all-clear after the restart; the pause and other alerts arrived too. A manual backup (`eta-…-manual.dump.age`, encrypted to the B1 key) cleared `backup_failed`.
- **Found and fixed:**
  1. The tester pressed Resolve (bot stays paused) instead of Return to bot, and the chat could then never go back to the bot: no screen offered it. Now the conversation page and a new **Paused chats** list on the queue have Return to bot (`return_paused`, audited). Unit and integration tests.
  2. Paused chats were invisible to staff (same fix).
  3. "Kohomada diposit karanne" and similar phrasings missed their trigger; the phrasings the tester typed were added. More will come from the pilot; the model handles the rest later.
- **Not shown yet:** the persistent menu on the tester's phone (the API confirms it; `futurework.md`).
- **Files:** `app/handoff/handoff.py`, `app/dashboard/conversations.py`, `app/dashboard/queue.py`, `app/dashboard/templates/{conversation,queue}.html`, `seed/messages.yaml`, `tests/integration/{test_handoff,test_screens}.py`, `Docs/technical-design.md` (v1.24), `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 38. Stage S21: model verification (in progress)

- **Asked (2026-11-11):** "why aren't we checking the AI model?" The user created the Vercel eval key ($10 credit), then: "I like Jev." For a demo: the bot replies with Jev on the temporary test Page, no shadow mode yet.
- **Found and fixed:**
  1. **Jev is a decision model.** The chat endpoint refuses it (HTTP 400). The client gained `AI_API=decisions`, which calls `POST /v1/decisions` with two single-choice questions (reply and language). The chosen option's probability maps to suitability: high at 0.75, medium at 0.5. The fake Gateway serves both APIs. Unit tests added.
  2. **Input limit 1500 → 3000** (migration 0006, code default, Settings screen). The 16 client messages' descriptions alone took about 1,500 tokens.
  3. **Language:** the conversation's language now beats the model's guess. The model had called short Sinhala turns English.
  4. **Descriptions** of OPENER_ANSWER, OFFER_LINK, and WITHDRAW_HOW are clearer ("how do I earn" is not a withdrawal; don't repeat the opening answer).
  5. **Silver labels:** `eval/prepare.py` keeps the Page's reply with each turn. `labels export` labels a turn with the template the staff actually sent, using `eval/page_keys.yaml`, which now covers all 16 messages. Unit tests added.
  6. Code review: a decision cost reported as a number (not only a string) is now counted too.
  7. Our test PostgreSQL moved from port 55432 to **55442**: another project's container (`hayleys-test-pg`) uses 55432 and must keep running.
- **Results** (746 held-out turns, `Docs/model-evaluation.md`):
  - Rules alone answered 22.8% at 93.1%.
  - Rules plus Jev answered 37.3% at 83.8% (the model's own choices 65.4%), never answered a turn staff were required for, sent nothing in the wrong language, and cost $0.03.
  - Rules plus Gemini 2.5 Flash-Lite answered 76.1% at 49.6%.
- **Decision (user):** Jev. Claude's recommendation, which the user did not overrule: no live AI on the real Page until the model is right at least 90% of the time, after shadow mode (S22).
- **Demo setup (dev only, `.env`):**
  - `MODE=live`, `AI_MODEL=typesafe-ai/jev-1.14.0`, `AI_API=decisions`, `AI_PRICE_VERSION=jev-1.14.0-2026-11`, with a `model_prices` row ($0.042 per million input tokens).
  - `AI_GATEWAY_KEY_LIVE` reuses the eval key for the temporary test Page. The real Page needs its own live key (BUD-07).
  - Jev answered real test messages, e.g. a misspelt deposit question, in 4–5 s.
- **Still open in S21:** tune on the tune split only, then measure held-out once; a fluent check of about 100 labels; the user approves the thresholds.
- **Files:** `app/routing/model_client.py`, `app/routing/acceptance.py`, `app/config.py`, `app/budget/ledger.py`, `app/dashboard/settings_ui.py`, `app/evaluation/labels.py`, `eval/prepare.py`, `eval/page_keys.yaml`, `migrations/versions/0006_model_input_limit.py`, `seed/messages.yaml`, `.env.example`, `docker-compose.test.yml`, `tests/conftest.py`, `tests/fakes/gateway.py`, `tests/unit/{test_model,test_evaluation,test_prepare}.py`, `tests/integration/{test_model,test_budget}.py`, `Docs/model-evaluation.md` (new), `Docs/technical-design.md` (v1.25), `Docs/implementation-plan.md`, `README.md`, `CLAUDE.md`, `futurework.md`, `backlog.md`.

---

### 39. Dashboard look and header (chore/dashboard-ui)

- **Asked (2026-11-12):** "I want to improve the UI of the dashboard. Think hard and do it. Try to optimize as possible. If you have any questions please ask me." No design questions were needed: no route, form field, role, or word the tests rely on changed.
- **Changed:**
  - **Look:** a new stylesheet with light and dark themes (the computer's setting by default; a switch in the account menu, kept in the browser), icons, status chips, stat tiles with bars, and a layout for phones (the queue and conversation lists become cards).
  - **Header on every page:** tabs with the current one marked, the count of open cases and of reviews waiting, and an automation light (on, or stopped with the reason). Renewed every 20 s by the new `GET /live`. The poll checks the session without extending it (`require(slide=False)`), so an abandoned tab still times out.
  - **Screens:** the conversation is a chat (customer left, bot and staff right, decisions as small notes); the queue colours long waits and a closing reply window; risky buttons (pause, delete, archive) look different from safe ones; Reviews shows each reply as a chat with the right verdict in green; Settings has a quick-jump bar and a scrollable terms list; the message editor shows the three languages side by side with a Save bar that stays in view.
  - **Speed:** static files are named by a hash of their content and kept for a year, so there is no check on every page, and an upgrade never shows the old look.
- **Checked in a browser** (a private preview with its own database and made-up data, not the demo): light and dark, desktop and phone width, found and fixed a sideways overflow caused by the hidden screen-reader text in the badges.
- **Tests:** new ones for the live poll (counts, the light, no session extension, an expired session), the marked tab and skip link, the cache headers, and that every asset and icon a template names exists. All 170 dashboard tests pass.
- **Files:** `app/dashboard/{live,auth,templating,main}.py`, `app/dashboard/static/{app.css,theme.js,icons.svg,favicon.svg}`, every template in `app/dashboard/templates/` (new `_ui.html`, `live.html`), `tests/unit/test_dashboard.py`, `tests/integration/{test_dashboard,test_screens}.py`, `Docs/technical-design.md` (v1.26), `Docs/runbook.md`, `backlog.md`, `CLAUDE.md`.

### 40. Messages as a CSV file (chore/messages-csv)

- **Asked (2026-11-12):** "As the first task today, I want to make this be able to import and export via CSV files or something. Think hard and do it." (the Messages list)
- **Changed:**
  - **Export:** **Messages** has an **Export CSV** button (all staff). One row per message, with every language, the no-name texts, buttons, and triggers. UTF-8 with a BOM so Excel shows Sinhala. Recorded in the audit log.
  - **Import (admins):** **Import CSV** opens a page with the download, a file box, and the rules. **Check the file** runs the whole import and rolls it back, then lists each message as new, changed (with the names of the changed fields), or no change. **Save these changes** runs it for real (the page carries the file's text in a hidden field, so no second upload). Errors name the row, and nothing is imported if any row is wrong.
  - **Rules:** the same checks as the editor (the rows go through the YAML importer's code); only the columns in the file change; a blank cell in a column that is there clears it, and a blank language text removes the language; a blank name keeps the name; the status is never changed by an import; new keys are created disabled; unknown or repeated column names are refused.
  - **Spreadsheet-friendly:** reads UTF-8 with or without a BOM, UTF-16 ("Unicode Text"), and `,`, `;`, or tab files. Cells that start with `=`, `+`, `-`, or `@` are written with a leading `'` and restored on import, so `+94...` is not turned into a number and a formula never runs.
- **Decisions (defaults, no question needed):** one file with packed button and trigger cells (`a | b | c` lines) rather than several files, because it is one thing to edit and upload; CSV only (no Excel `.xlsx`); no domains in the file (they stay in Settings); the YAML import stays for installs.
- **Found by the code review and fixed:** a huge number of minutes in a trigger crashed the save (the editor too; the checks now allow 1 to 100,000); a rename alone showed as an empty "Changed" and was lost for a message with no version (names are now listed, and a new `versions.rename` handles drafts); the import now takes the catalog lock before reading the values that absent columns keep; the save step no longer re-checks the size of the carried text; files with old Mac line endings (a single `\r`) are read; row numbers no longer come from splitting error text. Left as is: the importer asks the database a few times per message (fine for tens or hundreds of rows).
- **Checked:** the real catalog (17 messages, with Sinhala and hidden characters) exported and re-imported in a dry run: all 17 unchanged. A browser run on a private preview (made-up data): the check page, the save, and the new message. That found two things, both fixed: a hidden text box that showed on the page (new `[hidden]` style rule, with a test), and a confusing error when only a language's text was cleared (the language is now removed with its no-name text).
- **Tests:** 53 new ones (helpers, round trips through encodings, partial columns, clearing, new messages, row-numbered errors, rollback, clashes) and 4 for the screens (download, admin-only, check then save, problems). `make ci` result below.
- **Docs:** design v1.27 (new §11.4, routes in §16.2, a §24 row), requirements v2.4 (MSG-CAT-02, §13), runbook ("Edit the messages in a spreadsheet"), `CLAUDE.md`.
- **Files:** `app/tools/messages_csv.py` (new), `app/tools/messages.py` (an optional `outcomes` argument), `app/dashboard/messages_ui.py`, `app/dashboard/templates/{messages,message_import}.html`, `app/dashboard/static/app.css`, `tests/unit/test_messages_csv.py`, `tests/integration/test_messages_csv.py`, `tests/integration/test_screens.py`, `tests/unit/test_dashboard.py`

### 41. Clearer Telegram alerts and alert timing (chore/alert-messages)

- **Asked (2026-11-12):** "I also want to clean up the Telegram messages too. We should be able to change how far apart the check message sends when the system has no webhook activity. Also make the messages the Telegram bot sends more clear and easy to understand."
- **Changed:**
  - **Timing (admins, Settings, new "Alert timing" card):** how many minutes with no Facebook message before the alert (`webhook_silent_minutes`, 30 by default, 5 to 1440) and how often the reminders come while a problem lasts (`alert_repeat_minutes`, 30 by default, 5 to 1440). The reminder number applies to every alert, not only this one.
  - **Wording:** every message now has a mark (🔴 URGENT, 🟠 WARNING, 🔵 NOTICE), a title in words instead of the key, a plain sentence, **what it means**, **what to do**, and when it started. A reminder says it is a reminder, how long it has lasted, and when the next one comes. The last message is "✅ Fixed", with how long it lasted. The old "Since 17:11 ... for 1 h 30 min" mix (the start of the alert next to the current silence) is gone: the silence text now says "No message from Facebook since 16:41 (31 min ago)".
  - **Rule summaries** are plain sentences (the scheduler is "scheduler", and blocker codes such as `MANUAL_PAUSE` are explained in words). The dashboard banner shows the same titles.
- **Found by the code review and fixed:** the orange "Automation is stopped" banner on Overview also shows its reasons in words now (it showed codes such as `MANUAL_PAUSE`); "1 customer label" and "1 of 1 scheduler program has" read correctly in the singular; reminder times read "1 h" and "1 d", not "1 h 0 min"; the title helper sits with the other template helpers; the Settings card says the database alert always reminds every 30 minutes.
- **Decisions (defaults):** one global reminder interval, not one per alert; the watchdog's database alert always repeats every 30 minutes because it cannot read the database; plain text with emoji marks (Telegram needs no markup); no change to what is sent when (start, reminder, fixed).
- **Tests:** new ones for the texts (first message, reminder, fixed, unknown alert, every alert has a title, meaning, and step), the silence setting (longer, shorter, unusable, zero), the reminder setting, the Settings card (save, limits, admin only), and the banner title; the old wording tests were updated.
- **Docs:** design v1.28 (§17.3, §17.5 with a sample message, §6.7 settings, a §24 row), runbook §9 and §2.
- **Files:** `app/alerts/{wording(new),health,evaluate,watchdog}.py`, `app/dashboard/{settings_ui,overview}.py`, `app/dashboard/templates/{settings,overview}.html`, `tests/unit/test_alerts.py`, `tests/integration/{test_alerts,test_screens}.py`

---

### 42. Multiple Pages and added languages, documents only (docs/multi-page)

- **Asked (2026-11-21):** ETA runs ads on several Facebook Pages and wants the bot to handle them all. Answers: they cannot run all ads from one Page; 2–3 Pages now, more later; Pages for different countries need different messages; one staff team; a separate spending limit per Page; every Page starts with English, Singlish, and Sinhala, and admins can add another language later.
- **Explained:** today there is no translation step. The AI reads the original text and chooses a message ID from English descriptions; the bot sends that message's variant in the customer's language.
- **Decisions (user):** one bot for all Pages (option 2); one shared live AI key with a per-Page limit kept by the bot (key budget at least the sum of the caps); admins add Pages in the dashboard, with the token stored encrypted. **Defaults (assumed):** link allowlist, sensitive terms, the language list, and model thresholds are shared; a pause can apply to one Page or all; drift or a Gateway rejection pauses all Pages; added languages are recognized locally only by their alphabet; a new language runs on buttons and rules until its evaluation passes and the model is switched on for that Page and language; a message can be copied to another Page as a disabled copy.
- **Changed:** requirements 2.4 → 2.5 (§1, decisions table, new §3.1 PAGE-01 to PAGE-04, LANG-01, LANG-03, new LANG-04, MSG-CAT-01/02, RPL-03/04, LBL-01, new BUD-08, BUD-05, §7, DATA-01, §9, EVAL-01, T18, T19, §12, §13). Design 1.28 → 1.29 (new §26, §1, §6.1, §7.1, §19.1, §24 row). Plan 1.2 → 1.3 (new stage S24 before S20). `futurework.md`: added the translation option the user asked to be reminded about; removed "more than one Facebook Page" from out of scope. No code changed.
- **Files:** `Docs/messenger-support-v1-requirements.md`, `Docs/technical-design.md`, `Docs/implementation-plan.md`, `futurework.md`, `CLAUDE.md`, backups `Docs/messenger-support-v1-requirements.v2.4.md`, `Docs/technical-design.v1.28.md`, `Docs/implementation-plan.v1.2.md`

---

### 43. Demo done (docs/demo-done)

- **Asked (2026-11-21):** the user did the demo on the test Page with Jev replying live, and asked to mark it done.
- **Changed:** removed the demo from "Next steps"; noted it in `CLAUDE.md`.
- **Files:** `backlog.md`, `CLAUDE.md`

---

### 44. Guide for Meta business verification and App Review (docs/meta-verification-guide)

- **Asked (2026-11-21):** a document to follow for Meta business verification and app approval, with every small step, checked against current guidance online, simple to follow, without saying how long it takes.
- **User's answers:** ETA may not have a Meta business portfolio yet (guide covers checking and creating one); ETA has a website (privacy pages go there); not sure which business owns the test app (guide creates a new production app inside ETA's portfolio, which also keeps test and live apps separate, MSG-01); ETA is registered in Sri Lanka.
- **Found online (Meta's developer pages):** Advanced Access needs business verification and App Review; Meta says App Review is not needed to message only your own Page, but the customer's first name needs the Business Asset User Profile Access feature, so the guide applies for all of it. Each permission needs its own description and a screen recording, and at least one successful API call within 30 days. App settings for Live: display name, contact email, terms URL, icon 1024×1024, category, app purpose ("Yourself or your own business"), plus privacy policy and data deletion instructions URLs. Meta's Business Help Center pages could not be read automatically; those steps were checked against partner guides.
- **Changed:** new `Docs/meta-verification-guide.md` (Parts 0–9, a checklist, ready-to-paste permission descriptions and reviewer instructions, data handling answers, common problems, sources). Linked from `CLAUDE.md` and plan B1.4.
- **Files:** `Docs/meta-verification-guide.md`, `CLAUDE.md`, `Docs/implementation-plan.md`, `backlog.md`

---

### 45. PDF of the Meta guide (docs/meta-guide-pdf)

- **Asked (2026-11-21):** a PDF of `Docs/meta-verification-guide.md`.
- **Changed:** the user replaced "Olee AI" with "Anushka" as the contact in the guide. Added a blank line so the last reviewer-instruction line is its own paragraph. Made `Docs/meta-verification-guide.pdf` (A4, 13 pages) with pandoc and Chrome's print-to-PDF. To rebuild it after edits: pandoc to HTML, then Chrome headless `--print-to-pdf`.
- **Files:** `Docs/meta-verification-guide.md`, `Docs/meta-verification-guide.pdf`, `backlog.md`

---

### 46. S24: several Pages and added languages (stage/s24-multi-page)

- **Asked (2026-11-21):** "om start s24. if you have any questions you can ask me." No questions were needed: the user's earlier answers (one bot, separate messages and budgets per Page, one shared live AI key, admins add Pages and languages in the dashboard) covered it.
- **Built:** migration 0007 (`languages`, `pages`, `page_labels`; messages, button payloads, budget periods, and blockers get a Page; the first Page from `META_PAGE_ID` with its token encrypted); `app/meta/tokens.py` (Fernet, `PAGE_TOKEN_KEY` secret, new dependency `cryptography`); `app/pages.py` (connect, replace token, languages, pause, resume, remove, the webhook's Page list); per-Page Graph clients; webhook for every connected Page (and at once for a new one); routing per Page (triggers, buttons, menu, start message, candidates, AI only for the Page's AI languages, prompt naming the Page's languages, word for word S21's for the built-in three); detection of added languages by alphabet; budget, blockers, and reconciliation per Page with the shared key checked against the sum; labels and the Messenger menu per Page; YAML and CSV tools per Page (CSV columns follow the Page's languages); copy a message to another Page; dashboard Page switcher, Pages and Languages screens, Spend per Page plus the shared key; Settings keeps only shared settings; alerts name the Page; evaluation runs on a chosen Page; demo data on its own Page.
- **Code review (high):** 10 findings, all fixed: an unreadable token at send time was left "possibly sent" (now a definite `token_key` failure); shadow mode skipped Pages with the AI off; removing a Page left its blockers and queued replies; alphabet clashes on a language edit; old demo rows; language codes differing only by case; Meta called inside a transaction on token replacement; a disabled start message; Graph clients not closed; duplicated helpers.
- **Tests:** unit 1,158 and integration 650 (new `tests/unit/test_pages.py`, `tests/integration/test_pages.py`, updated helpers and the fake Meta), acceptance 18 with new T18 (two Pages, own messages, tokens, budgets) and T19 (an added language). `make ci` passes; coverage 99%.
- **Decisions (defaults, recorded in design §24):** a Page's key is its Meta Page ID; a paused Page is a `MANUAL_PAUSE` blocker for it; the first Page comes from the migration; the Page switcher is a cookie; a new Page is quiet until its cap is set; the AI is off for a new Page's languages until switched on.
- **Docs:** design v1.30 (§26 as built, §24 row), runbook 1.1 (adding a Page, the Page token key, restore and rotation), plan progress table.
- **Files:** `migrations/versions/0007_pages.py`, `app/pages.py`, `app/meta/tokens.py`, `app/db/models/pages.py`, `app/dashboard/pages_ui.py`, `app/dashboard/templates/pages.html`, `page.html`, and changes across `app/` (budget, routing, sending, handoff, meta, tools, dashboard, alerts, evaluation), `tests/`, `docker-compose*.yml`, `scripts/dev-secrets.sh`, `.env.example`, `pyproject.toml`, `uv.lock`, `Docs/`, `CLAUDE.md`.
- **Before the dev bot runs this:** run `scripts/dev-secrets.sh` (makes `secrets/page_token_key.txt`), keep `META_PAGE_ID` and `META_PAGE_ACCESS_TOKEN` in `.env` for the migration, then `make up`.

---

### 47. Dev bot moved to the S24 code, and S21 tuning (stage/s21-tuning)

- **Asked (2026-11-21):** "start Finish tuning the AI ... before that, we are in a old version for live bot ... do it first and then do this."
- **Dev bot switched to the S24 code:** a manual backup first (`eta-20261121T1416Z-manual.dump.age`); `scripts/dev-secrets.sh` made `secrets/page_token_key.txt`; rebuilt and started; migration 0007 moved the test Page into `pages`; the smoke check passed. The quick tunnel has a new address; the app webhook was re-registered by API (`POST /{app-id}/subscriptions`), the challenge answered through the tunnel, and the test Page is still subscribed to the four fields.
- **Found and fixed while tuning:**
  1. Evaluation must run from `worker-bg`: `migrate` has no internet, so run 8 failed every call (`model_rejected`).
  2. **Evaluation did not match live:** the model never saw earlier bot replies in evaluation, so it repeated the opening answer. `stage()` now records a Page reply that matches a message as a sent bot reply (decision and outbound row, rolled back with the case).
  3. Every model answer keeps its probability (`ModelOutcome.probability`, `eval.results.probability`, migration 0008, shadow mode too), so cut-offs are scored from one run.
  4. GAMES_LIST description: for customers who have the app, not new customers asking how to start.
- **Decisions (user):** count the client's script step as right too (`eval/also_right.yaml`, from the tune split only: OFFER_LINK with SEND_LINK or OPENER_ANSWER, DEPOSIT_HOW with BONUS or BANK_DETAILS); the user does the fluent check; Jev's "high" cut-off 0.90 (was 0.75).
- **Results:** tune split 70.5% → 81.4% strict when the model chose (93.8% with `also_right`). Held-out, run once (run 13): 34.6% answered, 96.2% right overall, 94.8% when the model chose (73 of 77), none sent when staff were required, no wrong language, $0.028. The labels of all 1,500 cases were re-exported and re-imported; only acceptable keys changed (446 cases gained an "also right" key).
- **For the user:** `eval/data/fluent-check-run13.csv` (100 held-out answers: all 88 model answers and 12 rule answers; open in Excel; local only).
- **Tests:** unit (probability kept, the new cut-off edges, `also_right` in pre-labels and the shipped file), integration (a decision run stores the probability; a mapped Page reply reaches the model as a bot turn and never as text; shadow results). `make ci` passes.
- **Docs:** design v1.31 (§10.1 cut-off, §20, §24 row), `Docs/model-evaluation.md` 1.1 (backup `Docs/model-evaluation.v1.0.md`), plan progress table.
- **Files:** `app/routing/{model_client,shadow}.py`, `app/evaluation/{run_eval,labels}.py`, `app/db/models/eval.py`, `migrations/versions/0008_eval_probability.py`, `eval/also_right.yaml`, `seed/messages.yaml`, `Dockerfile`, `.dockerignore`, `tests/fakes/gateway.py`, `tests/unit/{test_model,test_evaluation}.py`, `tests/integration/{test_evaluation,test_model}.py`, `Docs/technical-design.md`, `Docs/model-evaluation.md`, `Docs/implementation-plan.md`, `backlog.md`, `CLAUDE.md`.

---

### 48. S21 done (fix/s21-review)

- **Asked (2026-11-21):** "i looked at a sample and all seems fine. i cant check all 100 of them. so finish this stage"
- **Decision (user):** approves Jev, the 0.90 cut-off, and the report after a sample check; the full 100-row fluent check was not done. Shadow mode (S22) gives reviewed numbers on the real Page.
- **Code review (high) of S21:** 8 findings. Fixed 2: a badly shaped `eval/also_right.yaml` is now an error (it split a bare string into letters); evaluation stages a bot turn only for an enabled message. Docs corrected: the saved probability scores only higher cut-offs from one run. Noted, not changed: the model's pick below the cut-off is not kept; `also_right` is applied at export, so re-importing a fresh export overwrites reviewed labels (warning in `Docs/model-evaluation.md`); the eval file paths are relative, like `page_keys.yaml`; the report does not show the probability; two small YAML loaders.
- **Files:** `app/evaluation/{labels,run_eval}.py`, `tests/unit/test_evaluation.py`, `Docs/model-evaluation.md`, `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`.

---

### 49. Files in messages, documents only (docs/media-in-replies)

- **Asked (2026-11-21):** "i want to make the system able to provide answers with images videos and voice recordings. can you plan it". Then: "yes update the requirement documents and design documents."
- **Decisions (user):** for now the bot only **sends** media; understanding customer media comes later (voice notes, images and screenshots, videos; added to `futurework.md`). Files per language (with a "same for all" shortcut); the admin chooses per message whether the text goes before or after the files; up to 3 files per message per language; files-only variants allowed.
- **Defaults (assumed):** admins only add files (as with messages); files stored in PostgreSQL by checksum (in every backup); JPEG, PNG, GIF, MP4, MP3, M4A, at most 25 MB each (Meta's limit), type checked from the bytes; uploaded to each Page once with Meta's Attachment Upload API and again after 80 days (Meta keeps them 90, checked online); one request per bubble, buttons on the last; gates checked once before the first bubble; a failed or unknown bubble stops the rest and hands off, never resent; the first accepted bubble counts as sent (review, labels); the CSV shows file names only and the import keeps files; the model never sees files.
- **Changed:** requirements 2.5 → 2.6 (decisions table, MSG-CAT-01/02, new MSG-CAT-04 and MSG-08, REV-01, §7, DATA-01, §9, new T20, §13). Design 1.31 → 1.32 (new §27, §6.2, §11.1, §11.4, §12.3, §14, §16.2, §19.3, §21.2, §24 row). Plan 1.3 → 1.4 (new stage S25 before S20; its first step checks Meta's behaviour on the test Page). No code changed.
- **Files:** `Docs/messenger-support-v1-requirements.md`, `Docs/technical-design.md`, `Docs/implementation-plan.md`, `futurework.md`, `CLAUDE.md`, `backlog.md`, backups `Docs/messenger-support-v1-requirements.v2.5.md`, `Docs/technical-design.v1.31.md`, `Docs/implementation-plan.v1.3.md`

---

### 50. S25: files in messages (stage/s25-media)

- **Asked (2026-11-21):** "start it. if you have any questions you can ask me." No new questions: the user's earlier answers covered it.
- **Built:** migration 0009 (`media_files`, `page_media`, `message_versions.files_first`, `outbound_messages.parts`, `parts_sent`, `part_mids`, job kind `media_upload`); `app/messages/media.py` (type from the first bytes, 25 MB, 3 per language, stored once by SHA-256); variants with text, files, or both, and files-only; `app/sending/media_upload.py` (Attachment Upload API, re-upload after 80 days, warm-up job on enable and save); the send handler sends one request per bubble with `ob:<id>:<part>`, buttons on the last bubble, and stops and hands off on a failed or unknown bubble; echoes of bubbles; editor (add files, order numbers, remove, same files for all languages, text before or after), `GET /media/{id}` for staff, files on the message, preview, review, and conversation screens, file count in the list; YAML and CSV imports keep files, the CSV exports file names; Caddy body limit 80 MB.
- **Test on the test Page (25.1):** five uploads worked; a real reply (`file test`) arrived as text, picture, video, and voice note in order (the user confirmed on the phone); each file echo carried its own metadata; a picture with a button was accepted. Found: Meta answers a stale attachment id with code -1, subcode 2018012 (not code 100); the bot now handles both. The temporary test message was archived.
- **Code review (high):** 9 findings, all fixed: a refused copy in a later bubble was never re-uploaded; an echo arriving before the answer could end a reply after one bubble; a failed upload skipped the gates (now authorize decides, and nothing is uploaded for a paused Page or a staff-owned chat); HEIC, AVIF, and QuickTime passed as MP4; token errors escaped the upload; the admin's file name went to Meta (now `file<id>.<ext>`); the warm-up key blocked a later re-enable; the live check sent the files; a duplicated query.
- **Tests:** unit 1,191 (new `tests/unit/test_media.py`), integration 675 (new `tests/integration/test_media.py`, editor test in `test_screens.py`), acceptance 19 with new T20. `make ci` passes; coverage 99%.
- **Defaults (assumed, in design §27):** order numbers instead of up/down buttons; "same for all" uses the first language's files; a later bubble is not retried (staff finish the answer); an unused uploaded file is not cleaned up.
- **Docs:** design v1.32 §27 as built, runbook 1.2 (how admins add files; backups hold them), `Docs/meta-feasibility.md` (S25.1), plan progress table.
- **Files:** `migrations/versions/0009_media.py`, `app/db/models/{media,messages,decisions,jobs,__init__}.py`, `app/messages/{media,validate,versions,render}.py`, `app/sending/{media_upload,authorize,dispatch,reconcile}.py`, `app/meta/graph.py`, `app/routing/{acceptance,context}.py`, `app/tools/{messages,messages_csv}.py`, `app/jobs/celery_app.py`, `app/dashboard/{messages_ui,reviews,conversations}.py`, templates (`message_edit`, `message`, `message_preview`, `messages`, `reviews`, `conversation`, new `_media`, `_reply`), `app/dashboard/static/app.css`, `deploy/Caddyfile`, `tests/`, `Docs/`, `CLAUDE.md`.

---

### 51. Translate first, documents only (docs/translate-option)

- **Asked (2026-11-21):** "start to build the translate-to-English option. first start with the documentation." Claude corrected an earlier slip: the option the user asked for (`futurework.md`) translates the customer's text to English so the AI chooses better; it is not mainly a staff view.
- **Decisions (user):** translator Gemini Flash-Lite; switched on per Page and language; staff see the English translation; compare on the practice questions before it can be switched on.
- **Defaults (assumed):** only turns that reach the AI are translated (buttons and rules read the original); the reply language and the reply are unchanged; the customer turns of the AI's context are translated in one request; both requests count toward the Page's budget, each with its own reservation; translation failure, a 4 s timeout, or no budget falls back to the original text; a Gateway 402 pauses as for any model request; the translation of the latest turn is stored for staff, purged with customer data; the switch needs a finished evaluation run with translation and at least 20 scored cases in that language; shadow mode follows the switch.
- **Changed:** requirements 2.6 → 2.7 (§1 exclusions, decisions table, PAGE-02, RPL-03, new RPL-05, REV-01, §7, DATA-01, EVAL-02, new T21, §13). Design 1.32 → 1.33 (new §28, §10.1, §14, §15.1, §18, §19.1, §21.2, §24, §26.1). Plan 1.4 → 1.5 (new stage S26 before S20; its first step checks the Gateway with the eval key). The translation item left `futurework.md` (decided). No code changed.
- **Files:** `Docs/messenger-support-v1-requirements.md`, `Docs/technical-design.md`, `Docs/implementation-plan.md`, `futurework.md`, `CLAUDE.md`, `backlog.md`, backups `Docs/messenger-support-v1-requirements.v2.6.md`, `Docs/technical-design.v1.32.md`, `Docs/implementation-plan.v1.4.md`

---

### 52. S26: translate first (stage/s26-translate)

- **Asked (2026-11-21):** "start".
- **Gateway check (26.1):** three Flash-Lite versions translated made-up Sinhala and Singlish lines equally well, kept `<NAME>`, and ignored an instruction inside a message; about 1.3–1.5 s each after the first call. Pinned `google/gemini-2.5-flash-lite` (cheapest, $0.10 / $0.40 per million tokens); price row `gemini-2.5-flash-lite-2026-11` added to the dev database; the Gateway reports cost as `usage.cost`.
- **Built:** migration 0010 (`pages.translate_languages`, `model_attempts.task`, `decisions.translation` and `translation_status`, `eval.runs.translate`); settings `TRANSLATE_MODEL`, `TRANSLATE_PRICE_VERSION`; `app/routing/translate.py` (request, strict schema, checks, input bound, one helper for live, shadow, and evaluation); budget admission for a translation (its own reservation; no price row means no translation); the decide handler translates in phase B and falls back to the original on failure, timeout, or no budget, and a Gateway 402 pauses as before; recovery settles both attempts; Delete customer data and the purge null the translation; `run_eval --translate`, report header; Pages screen switch per language with the "tested first" gate (20 scored cases, failed calls not counted) showing precision with and without translation; the translation on the review and conversation screens.
- **Code review (high):** 10 findings. Fixed 9: evaluation with translation crashed on every case (it looked for the decision outside the case transaction); the gate counted failed cases; a crashed turn left the translation reservation behind; the translation timeout did not drop the connection; the translation input was not kept to its reservation's size; evaluation and shadow left out the translation's cost; the report did not say a run translated; the Pages screen showed no comparison; duplicated code between live and shadow. Noted, not changed: the translator repeats a few lines of the selection client (ponytail note in design §28).
- **Comparison (26.5, tune split):** without translation 113 AI answers at 95.8% right; with translation 146 at 93.3%. Sinhala 63 → 81 answers at the same quality (94.5% → 94.3%); Singlish 43 → 57, 100% → 93.0%. No send where staff were required. Cost $0.029 → $0.041 for 754 turns; AI time 0.5 s → 1.7 s. Translation stays off until the user switches it on.
- **Tests:** unit (new `tests/unit/test_translate.py`), integration (new `tests/integration/test_translate.py`: end to end, fallbacks, 402, rules never translate, purge, evaluation, shadow, the gate, crash recovery, input bound), acceptance T21. `make ci` passes.
- **Docs:** design v1.33 §28 as built, runbook 1.3 (how to test and switch on translation), `Docs/model-evaluation.md` (translator check and comparison), plan progress table.
- **Files:** `migrations/versions/0010_translate.py`, `app/routing/{translate,decide,shadow,model_client,context}.py`, `app/budget/ledger.py`, `app/config.py`, `app/db/models/{pages,decisions,budget,eval}.py`, `app/pages.py`, `app/ops/purge.py`, `app/evaluation/{run_eval,report}.py`, `app/dashboard/pages_ui.py`, templates (`page`, `reviews`, `conversation`), `.env.example`, `docker-compose.test.yml`, `tests/`, `Docs/`, `CLAUDE.md`.

---

### 53. Language detector, documents only (docs/ai-language-detector)

- **Asked (2026-11-22):** "add an option to choose the language detector: first the one we have, the new one sends it to an LLM. We need a smaller model for that."
- **Decisions (user):** by default the AI is asked only when the word lists are unsure, with an option to ask for every message; test both Jev (language question only) and Gemini 2.5 Flash-Lite, then pick; chosen per Page; documents first.
- **Defaults (assumed):** word lists stay the default and the fallback; buttons, menu taps, and attachments are never sent; a menu choice wins; the AI picks only among the Page's languages or unknown, from redacted text; timeout 2 s; the cost counts toward the Page; the call happens before the decide lock and once per event (a retry does not pay again). Found while planning: the practice questions' language labels were made by the word lists, so they would favour the word lists; the test scores against the language the staff replied in instead.
- **Changed:** requirements 2.7 → 2.8 (decisions table, new LANG-05, EVAL-02, DATA-01, new T22, §13). Design 1.33 → 1.34 (new §29, §19.1, §21.2, §24, §26.1). Plan 1.5 → 1.6 (new stage S27 before S20). No code changed.
- **Files:** `Docs/messenger-support-v1-requirements.md`, `Docs/technical-design.md`, `Docs/implementation-plan.md`, `CLAUDE.md`, `backlog.md`, backups `Docs/messenger-support-v1-requirements.v2.7.md`, `Docs/technical-design.v1.33.md`, `Docs/implementation-plan.v1.5.md`

### 54. Gateway tag fee: no tags, count the billed total (fix/gateway-tag-fee)

- **Found (2026-11-22, during the S27.1 check):** the Vercel AI Gateway bills $0.000075 for each request tag. Every AI call sent two (environment and request id), about $0.00015 a call, around 8 times the model's own cost. The recorded cost was the model's `cost` only, so Page budgets under-counted the real bill. Nothing reads the tags; the live and evaluation keys already separate the spend.
- **Decision (user):** remove the tags from every AI request and count every fee the Gateway reports.
- **Changed:** selection (chat and Decisions API) and translation requests carry no `providerOptions` tags. The recorded cost is the Gateway's billed total (`usage.gateway_cost` or `provider_metadata.gateway.gatewayCost`), else `cost` (`model_client.billed`). Tests updated, plus a test for the billed total. Design 1.34 → 1.35 (§10.1, §28, §29, §24).
- **Files:** `app/routing/model_client.py`, `app/routing/translate.py`, `tests/unit/test_model.py`, `tests/unit/test_translate.py`, `tests/integration/test_model.py`, `Docs/technical-design.md`, `CLAUDE.md`, `backlog.md`

### 55. S27: language detector per Page (stage/s27-language-detector)

- **Asked (2026-11-22):** "start it" (build the language detector designed in #53).
- **Decisions (user):** remove the billed Gateway tags (#54, found in the 27.1 check); **Jev** as the detection model after the comparison (faster, no time-outs, names more unclear turns, never contradicts Sinhala script).
- **Built:**
  - Migration 0011: `pages.language_detector` (words, ai_unsure, ai_always; default words), `events.ai_language` and `ai_language_status`, `model_attempts.task` gains `detect` and `event_id` (partial index), `eval.cases.reply_language`, `eval.runs.route` gains `detect`. Config `DETECT_MODEL`, `DETECT_API`, `DETECT_PRICE_VERSION` (Jev pinned in `.env`).
  - `app/routing/detect.py`: both request shapes (Jev with one language question, or a chat model with a strict schema), the probability floor (0.5), parsing, `wants_ai`, and phase 0 (`ask`) before the decide lock: skips the word lists, non-text turns, staff-owned or superseded turns, menu languages, and anything phase A hands off regardless (pending attachment, backlog, paused Page, stale turn, sensitive topic); admits a `detect` attempt with the event id, marks the event so a crash never asks twice, calls, settles, and saves.
  - Phase A uses an AI language of the Page as a clear turn with reason `ai` (a menu choice still wins).
  - `ledger.admit` takes the task from one table (select, translate, detect); token bounds for detection 600 in and 60 out (measured).
  - One Gateway call helper (`model_client.call`) for selection, translation, and detection.
  - `app.evaluation.detect_eval` (runs, `--report`, `latest` for the Pages screen); `labels import` fills `reply_language`.
  - Dashboard: **Language detection** on the Page screen with the last test, a guard needing the detection model and its price; "found by the AI" on the review and conversation screens.
  - Fake Gateway answers language-only requests. Tests: unit (`test_detect.py`, phase A in `test_decide.py`), integration (`test_detect.py`, screens), acceptance T22.
- **Results (tune split, runs 22 to 26):** see `Docs/model-evaluation.md` 1.2. Jev when unsure: 113 of 674 text turns asked, 42 given a language, 0.4 s, $0.002 for the run. The staff reply's language proved a weak label (staff mix Sinhala letters and Singlish), so the report adds "disagreed with sure word lists" and "unclear turns named". Fluent labels for the unclear turns added to `futurework.md`.
- **Careful (happened during this stage):** importing the old `eval/data/labels.csv` (10 November) overwrote 400 cases' acceptable keys, and re-exporting from `turns.jsonl` added 6,648 new cases. Fixed at once: the new cases were deleted and the labels re-exported and re-imported as on 21 November (1,500 cases, 446 with an "also right" key, matching #50). Lesson: `labels import` inserts every turn in the CSV; only import a CSV of the 1,500 cases.
- **Code review (high):** 9 findings. Fixed 8: phase 0 never sends turns that go to staff anyway; switching on AI detection needs a price row; a malformed probabilities list is `invalid` instead of an error; one call helper instead of three copies; one list of detector names; an index for the retry lookup; phase A builds the AI resolution directly; this backlog entry. Not changed: the Pages screen sums the last runs' rows in Python (three runs of under 1,000 rows).
- **Docs:** design 1.35 → 1.36 (§29, §10.1, §19.1, §24), runbook 1.3 → 1.4 (choose the detector), model evaluation 1.1 → 1.2, plan progress, `CLAUDE.md`, `futurework.md`.
- **Files:** `migrations/versions/0011_language_detector.py`, `app/routing/{detect,decide,model_client,translate}.py`, `app/budget/ledger.py`, `app/config.py`, `app/db/models/{pages,conversations,budget,eval}.py`, `app/pages.py`, `app/evaluation/{detect_eval,labels}.py`, `app/dashboard/pages_ui.py`, `app/dashboard/templates/{page,reviews,conversation}.html`, `tests/fakes/gateway.py`, `tests/support/flow.py`, `tests/unit/{test_detect,test_decide,test_model}.py`, `tests/integration/{test_detect,test_screens}.py`, `tests/acceptance/test_acceptance.py`, `docker-compose.test.yml`, `.env.example`, `Docs/*`, backups `Docs/technical-design.v1.35.md`, `Docs/runbook.v1.3.md`, `Docs/model-evaluation.v1.1.md`.

### 56. Translate to English first: on for Sinhala on the test Page (chore/test-page-sinhala-translation)

- **Asked (2026-11-22):** "switch on translate to English for Sinhala on the test Page".
- **Done:** `update_page` (audited, as the dashboard does) set `translate_languages = {si}` on the temporary test Page. The gate passed: run 16 with translation scored 309 Sinhala cases, 95.1% right. Singlish and English stay off. Only Sinhala turns that reach the AI are translated; rules and buttons are unchanged. Turn it off on the Pages screen (untick the box).
- **Files:** `backlog.md` (database setting only, no code).

### 57. Dashboard redesign: sidebar, indigo, per-day charts (chore/dashboard-ui-redesign)

- **Asked (2026-11-22):** "a full UI design for dashboards... make sure everything looks fine and good."
- **User's answers:** left sidebar (not the top bar); indigo colour; also add simple charts (not only the look); make a temporary test admin to check the screens in a browser.
- **Done:** new `base.html` with a left sidebar in two groups (Daily work, Setup) and, at its foot, the Page switcher (now sends on change), the automation light, and the account menu; on screens under 1024 px a top bar with a menu button slides it in. New `app.css` (same class names, indigo, softer cards, tables, alerts, empty states, sign-in background). Overview: one row of number tiles and a **Per day** chart (customer messages, auto-replies, handoffs). Spend: an **AI cost per day** chart; the review-mode and Gateway-total boxes now sit side by side. Charts are SVG drawn by the server (`app/dashboard/charts.py` + `day_chart` macro): no library, no script, CSP unchanged; hover boxes and a "Show as a table" view; line colours checked for colour-blind separation in both themes. Every screen checked in light, dark, and phone size. Menu links, badge ids, and the live poll are unchanged, so the old tests still hold.
- **Assumed:** chart days follow the display time zone; a one-day Overview period shows a note instead of a chart.
- **Tests:** `tests/unit/test_charts.py` (new); chart checks added to the Overview and Spend screen tests.
- **Docs:** design 1.36 → 1.37 (§16.2, §16.4, §24), runbook 1.4 → 1.5 (daily check), `CLAUDE.md`.
- **Files:** `app/dashboard/{charts,overview,spend}.py`, `app/dashboard/templates/{base,_ui,overview,spend,reviews,messages}.html`, `app/dashboard/static/{app.css,theme.js,icons.svg,favicon.svg}`, `tests/unit/test_charts.py`, `tests/integration/test_screens.py`, `Docs/technical-design.md`, `Docs/runbook.md`, `CLAUDE.md`, `backlog.md`.

### 58. Fix: page slid under the sidebar on wide windows (fix/sidebar-overlap)

- **Asked (2026-11-22):** the user's screenshot showed the Overview title cut off ("verview") behind the sidebar.
- **Cause:** a rule for windows 1,700 px and wider centred the page across the whole window, so its left edge fell under the sidebar.
- **Fix:** the body now keeps the sidebar's width free on the left (`padding-left`), and the page centres in the space that is left. Checked at 1,200, 1,750, and 2,500 px: the page starts right of the sidebar every time. Phones are unchanged.
- **Files:** `app/dashboard/static/app.css`, `backlog.md`.

### 59. Fix the dropped tunnel, then a permanent tunnel on ETA's domain (chore/named-tunnel)

- **Asked (2026-11-22):** "is the service down, because I'm not getting the replies"; then "they have a Cloudflare domain, tell me what to do"; the user got the token from ETA's developers.
- **Cause of the outage:** the quick tunnel lost its connection on 21 November at 22:26 (repeated QUIC "control stream" failures) and never recovered; the bot itself was up. On 22 November the quick tunnel was restarted (new address) and the test app's webhook re-registered as a stopgap.
- **Done (2026-11-23):** ETA created the tunnel `eta-test` in its Cloudflare account (hostname `hooks-test.etabets.com`, path `/webhooks/meta`, service `http://webhook:8001`, everything else 404). The user saved the token as `secrets/tunnel_token.txt` (git-ignored). New `cloudflared` service in `docker-compose.yml` reading it as a Compose secret (`--token-file`). QUIC kept dropping here too, so it runs `--protocol http2` (TCP 7844, stable). The first hostname, `hooks-test.etaplay.com`, hit a whole-zone 301 redirect in ETA's Cloudflare; ETA moved it to etabets.com. Checks through the public hostname: challenge with the token answered, wrong token 403, other path 404, unsigned POST 401. The test app's webhook now points at `https://hooks-test.etabets.com/webhooks/meta`; the quick tunnel container is removed. A real message (17:22:40) got its reply accepted by Meta at 17:22:46.
- **Decision:** a token from Cloudflare's dashboard instead of a credentials file and `config.yml` in the repository (simpler for the client; the rules live in Cloudflare). The live tunnel `eta-prod` (`hooks.etabets.com`) comes in S20.
- **Note:** `docker compose up` now needs `secrets/tunnel_token.txt`.
- **Docs:** design 1.37 → 1.38 (§3.3, §24), runbook 1.5 → 1.6 (install step 4, changing secrets), plan B1.5, `Docs/meta-feasibility.md`, `futurework.md` (domain item removed: done for testing), `CLAUDE.md`.
- **Files:** `docker-compose.yml`, `Docs/*`, `futurework.md`, `CLAUDE.md`, `backlog.md`.

### 60. Load test with a slow AI (chore/load-test-ai)

- **Asked (2026-11-22):** "have we tested the system with 100s of users?", then "run the test now"; on 2026-11-25, "commit the changes left".
- **Changed:** `scripts/load.py` has a new `--ai-delay` option. With it, every message is free text the rules miss, so each one asks the fake AI, which waits that many seconds. The result also counts handoffs by reason.
- **Results (test stack, 2 minutes each):** rule replies at 135 a minute: p95 1.59 s, PASS. AI at 2.5 s and 45 a minute: p95 4.13 s, PASS. AI at 2.5 s and 135 a minute: all 270 replied with no handoffs, but p50 31.1 s and p95 54.8 s, FAIL.
- **Finding:** 4 fast workers can make about 96 AI choices a minute when each takes 2.5 s. Real Jev answers in about 0.5 s (about 480 a minute), so real traffic is fine. Raising worker-fast from 4 to 8 would double the headroom. That is offered to the user and not done yet.
- **Files:** `scripts/load.py`, `backlog.md`.

---

### 61. Website policies for Meta App Review (docs/website-policies)

- **Asked (2026-11-27):** "write me a privacy policy + Term and services + User data deletion policy document as a word file". Earlier the user said ETA has no BR, Olee AI cannot own the app, and the app may sit under another registered business the user runs.
- **Changed:** new `Docs/website-policies.docx`: privacy policy, terms of service, and data deletion policy, written to match guide Part 6 and how the bot really handles data. The business name, address, BR number, contact details, dates, working hours, minimum age, and how long data is kept are highlighted placeholders.
- **Assumed:** data kept for 12 months (a placeholder; `futurework.md` still says "keep everything" until decided), deletion within 30 days, Sri Lankan law. Product-neutral wording.
- **Files:** `Docs/website-policies.docx`, `backlog.md`.

### 62. Oracle Cloud A1 hosting option (chore/oracle-a1)

- **Asked (2026-12-15):** "create a seperate branch, in which we will create a version of this that is compatible with the orecal always free tier server", because the app must be online while Meta reviews it.
- **User's answers:** the `free-arm` server in the `ravanoratechnologies` Oracle account (2 OCPU, 12 GB, Ubuntu 24.04, London, `132.145.19.156`; the first server offered was the wrong one); dashboard through a web address with a Cloudflare Access login; the test Facebook setup first; start with an empty database.
- **Changed:** `docker-compose.oracle.yml` (Caddy publishes no port and joins `edge`); `deploy/Caddyfile.oracle` (plain HTTP behind the tunnel, `X-Forwarded-Proto: https` for the login's Origin check, client address from `Cf-Connecting-Ip`, same headers); `scripts/oracle-deploy.sh` (sends `git archive HEAD` over SSH, builds on the server); two unit tests. Requirements 2.9, design 1.39 (§30), runbook 1.7 (§12).
- **Deployed (2026-12-15):** Docker and Compose installed from Ubuntu's packages; `.env` (with `COMPOSE_FILE` and `DASHBOARD_HOST=support-test.etabets.com`, without `LAN_IP`) and the test tunnel token copied by `scp`; new database and Redis passwords and Page token key made on the server; `scripts/oracle-deploy.sh` built and started all services healthy. The bot uses about 0.9 GB of memory.
- **Fix found on Linux:** a bind-mounted secret keeps its host owner and mode, so postgres (uid 999) and cloudflared could not read mode-600 files. The deploy script now sets the files to 644 inside a 700 `secrets/` folder.
- **Checked:** the tunnel registers 4 connections (London); `https://hooks-test.etabets.com/webhooks/meta` answers 403 through it (up, nothing sent); through Caddy as the tunnel sends it, `/login` answers 200 with the security headers and no `Server` header, a login post with the right https Origin passes the origin check (wrong password, 400), another Origin is refused (403), the visitor address comes from `Cf-Connecting-Ip`, and `/healthz` is 404. The test login rows were deleted.
- **Deferred (user, 2026-12-15):** the Cloudflare dashboard hostname and Access login, moved to `futurework.md`. Meanwhile the dashboard opens through an SSH link to the dashboard container (`http://localhost:8080` in Chrome; tested: login page 200, same-origin login post passes the origin check).
- **Still to do (user):** later, in Cloudflare, add `support-test.etabets.com` to `http://caddy:80` and the Access email login (runbook §12.1); create the first admin and load the sensitive terms on the server (runbook §4 steps 6 and 10); connect the test Page on Pages. Keep the Mac stack stopped while the server runs (one tunnel connector).
- **Files:** `docker-compose.oracle.yml`, `deploy/Caddyfile.oracle`, `scripts/oracle-deploy.sh`, `tests/unit/test_dashboard.py`, `Docs/messenger-support-v1-requirements.md`, `Docs/technical-design.md`, `Docs/runbook.md`, `backlog.md`, `futurework.md`.

---

## Current state

| Item | Version | Path |
| --- | --- | --- |
| Requirements | 2.9 draft | `Docs/messenger-support-v1-requirements.md` |
| Technical design | 1.39 draft | `Docs/technical-design.md` |
| Operator runbook | 1.7 | `Docs/runbook.md` |
| Implementation plan | 1.6 | `Docs/implementation-plan.md` |
| Old versions (backups) | requirements 1.0, 1.1, 2.4, 2.5, 2.6, 2.7; design 1.28, 1.31, 1.32, 1.33; plan 1.2, 1.3, 1.4, 1.5; model evaluation 1.0 | `Docs/*.v1.0-original.md`, `Docs/*.v1.1.md`, `Docs/*.v2.4.md`, `Docs/technical-design.v1.28.md`, `Docs/implementation-plan.v1.2.md` |
| Application code | S0 to S19, S21, S24 to S27 done (tags `stage-0` to `stage-19`, `stage-21`, `stage-24` to `stage-27`, `stage-b3`), client message templates | `app/`, `migrations/`, `tests/` |

## Next steps

Follow `Docs/implementation-plan.md`:

- **Messenger by browser (temporary until Meta verification):** S28 and S30 are merged into `main` (tags `stage-28`, `stage-30`). Before S31 (the pilot on the real Page): the S30.1 next-day checks, and a live try of a language switch, a recording, and logging out on purpose.
- **Telegram Business (new, 2026-12-19):** first B4.1 from you (a spare SIM with a test Telegram account, a second phone as the customer, and a test customer bot in BotFather with Business Mode on). Then S28: its first task tests the open points on that account before any building. Then S29, the Telegram pilot, which may go live before Facebook.
0. **Oracle server (branch `chore/oracle-a1`, running on `free-arm`, `132.145.19.156`):** add the dashboard hostname and Access login in Cloudflare (runbook §12.1), create the first admin, connect the test Page. Redeploy with `scripts/oracle-deploy.sh ubuntu@132.145.19.156`.
1. **Try the language detector on the test Page** (optional): open Pages, choose "AI when the word lists are unsure", and send a short unclear message such as "hari bro".
2. **For ETA, now:** follow `Docs/meta-verification-guide.md` (business verification and App Review). Olee AI drafts the website privacy pages and joins Parts 5, 8, and 9.
3. **S20: the real ETA Pages.** Needs, from you: Meta business verification and App Review, the live tunnel `eta-prod` (`hooks.etabets.com`, same steps as `eta-test`), the host computer, and a separate live Vercel key. Then the rules-only pilot, shadow mode (S22), and live AI (S23) at 90% or better.
4. **Optional:** let the bot work on 8 replies at once instead of 4 (worker-fast `-c 8`), then rerun the slow-AI load test.
5. Later, for you: the persistent menu on a phone; the Sinhala and Singlish wording; fluent labels for the detector's unclear turns.

## 2026-12-15: Oracle test server switched to the Foundry Academy Meta app

- Asked: test the system with a new, business-verified app (Foundry Academy) and take it live before connecting ETA's real Pages.
- Done: the user put Foundry's app ID and secret in `.env`; a new webhook verify token was made; the three values were copied to the Oracle server's `.env` (old copy saved there as `.env.bak-temp-app`) and the bot restarted. The public webhook check passes with the new token.
- Next: verify the webhook in Foundry's Messenger settings, connect a Foundry Page in the dashboard, test a reply, then App Review (meta-verification-guide Part 8). The old test Page on "Temp ETA Support Bot" no longer works with this server.
- Files: `.env` (local and server), backlog.md.

## 2026-12-15: Foundry Academy Page connected, four test messages loaded

- The Foundry Academy Page (1260317183837243) is connected on the Oracle test server with a never-expiring Page token that has all five Page permissions (made in Graph API Explorer; the first token from Messenger settings had only `pages_messaging`). Labels still need the Page's label terms accepted in Business Suite, then "Set up labels and menu".
- New `seed/foundry-messages.yaml`: WELCOME (buttons to the others), COURSES, HOW_TO_JOIN, CONTACT, in en, si, and si-Latn. Imported switched off. Greetings hi/hello/hey stay with the user's own HELLO message.
- Next: switch the four messages on, set WELCOME as the Page's start message, test from a personal account, then App Review.

## 2026-12-15: Default language per Page (LANG-06, design §31)

- Asked: a first "hi" on the Foundry Academy test Page went to staff with LANGUAGE_UNCLEAR. The user chose to add a default language for each Page ("yes add a default language for each page").
- Changed: new `pages.default_language` (migration 0012). When a turn has no language at all (nothing clear, nothing remembered or chosen), the decide handler uses the Page's default for that turn only, with reason `default`; it is never remembered, and a known language always wins. The Page screen has a **Default language** choice (None keeps the old behavior). Saving refuses a default outside the Page's languages.
- Docs: requirements v2.10 (LANG-02 note, new LANG-06, §13), design v1.40 (§9.4 resolution table, §24, new §31).
- Tests: integration for decide (default used and not remembered, remembered wins, unused default ignored), Page update, and the Page screen; unit fake Page updated.
- Files: migrations/versions/0012_default_language.py, app/db/models/pages.py, app/routing/decide.py, app/pages.py, app/dashboard/pages_ui.py, app/dashboard/templates/page.html, tests/integration/test_decide.py, tests/integration/test_pages.py, tests/integration/test_screens.py, tests/unit/test_decide.py, tests/support/flow.py, Docs/messenger-support-v1-requirements.md, Docs/technical-design.md.
- Next: deploy to the Oracle server, set English (or another) as the Foundry Page's default, test "hi" again.
- 2026-12-15: default language merged into chore/oracle-a1 and deployed to the Oracle server (migration 0012 ran, all containers healthy). Next: the user picks a default language on the Foundry Page.
- 2026-12-15: Oracle server: the first AI call opened LEDGER_DRIFT ("No price row for the configured model"): the fresh server database had no `model_prices` row. Added `jev-1.14.0-2026-11` for `typesafe-ai/jev-1.14.0` (42,000 micro-USD per million tokens in and out; output set equal to input to stay on the safe side) and cleared the blocker. A new install needs this row before the AI is switched on (add to the runbook's Oracle steps).
- 2026-12-15: runbook 1.8: install step 11 "Add the AI price" (model_prices row; section 12.3 now points to steps 6, 10 and 11). Files: Docs/runbook.md, backlog.md.
- 2026-12-15: Foundry Academy App Review: videos A, B and C recorded; the Page was removed and connected again (labels and menu set up again). Labels needed the Page to create a new label in Business Suite before Meta accepted the terms. New Docs/foundry-app-review-texts.md: the guide's Part 8 texts for Foundry Academy (permissions, data answers, reviewer steps, one description per item). Files: Docs/foundry-app-review-texts.md, backlog.md.
- 2026-12-15: Foundry Academy privacy policy draft (Docs/foundry-privacy-policy.md) for the App Review form's Privacy Policy URL; the user publishes it as a Google Doc (no Google Drive connector in this chat). Email and phone left as [placeholders].

## 2026-12-16: Foundry Page token renewed
- The Page token from Video A was short-lived and expired (META_AUTH 190/463). Exchanged a fresh user token for a long-lived one, took the never-expiring Page token from me/accounts (debug_token: expires_at 0, 6 scopes), saved it with replace_token on the Oracle server, and resolved the META_AUTH blocker. Removed META_USER_TOKEN from the local .env.
- Lesson: a Page token made in the Graph API Explorer from a short-lived user token expires within hours; always exchange it first.
- Files: backlog.md (server DB only otherwise).

## 2026-12-19: Telegram Business planned (docs/telegram-business)

- Asked: a way to reply to customers on Telegram. After talking it through, the user chose Telegram Business (customers write to a phone number; the bot replies on behalf of that account; staff reply in the Telegram app), and asked to update the design documents and make an implementation plan.
- Found (Telegram's documentation, 2026-12-19): connecting a business bot does not need Premium (Bot API 10.0, 8 May 2026); the bot can reply only in chats with a customer message in the last 24 hours; it can mark messages read (`readBusinessMessage`); reply keyboards are not supported on business messages, and inline button taps are not clearly documented; the documentation does not say whether staff-typed messages reach the bot.
- User's answers: each Telegram account works like its own Page (own messages, languages, budget); Telegram may go live before Facebook.
- Decisions with defaults (no user change needed): a separate customer bot, apart from the alerts bot; an admin approves each connection, because anyone could connect the public bot; handoff stays silent, with answered chats marked read so handed-off chats stay unread for staff; buttons only if the first test shows taps arrive; plain text only; pictures over 10 MB refused on Telegram Pages; Telegram Pages have no labels, menu, ice breakers, start message, or referrals.
- Changed: requirements v2.11 (new §3.2, TG-01 to TG-08, step 1a, T23, and related lines); technical design v1.41 (new §32, plus §1, §2, §3.1, §3.3, §5, §7.1, §16, §24); implementation plan v1.7 (B4, S28, S29, three risks); `CLAUDE.md` (stage line, outbound services, document versions). Backups: `Docs/messenger-support-v1-requirements.v2.10.md`, `Docs/technical-design.v1.40.md`, `Docs/implementation-plan.v1.6.md`.
- Files: Docs/messenger-support-v1-requirements.md, Docs/technical-design.md, Docs/implementation-plan.md, the three backups, CLAUDE.md, backlog.md.

## 2026-12-19: Telegram check: connecting a bot without Premium (docs/telegram-premium-check)

- Asked: test whether a Telegram account can connect a business bot without paying, before building. The user's macOS app (13.3) shows Telegram Business only behind Premium ($4.99 a month) and has no "Chat Automation" menu.
- Done: the user made a test bot `@eta_test_support_bot` in BotFather (Business Mode is now called **Secretary Mode** there) and a my.telegram.org app. A throwaway script outside the repo (scratchpad, Telethon) signed in to the user's own account with a login code typed by the user in their own Terminal, and asked Telegram to connect the bot with reply and read rights, managing one chosen chat; then disconnected it and signed out. Nothing was saved; the private file with the keys was deleted afterwards.
- Result: **Telegram accepted the connection on an account without Premium.** The bot received the `business_connection` update (`getMe` shows `can_connect_to_business: true`). A connection that manages no chats is refused (`BUSINESS_RECIPIENTS_EMPTY`). Still open for S28.1: how an owner connects without Premium in the app itself (the menu may only be in newer apps), replying, staff messages, buttons, mark as read.
- Note: the bot's first token appeared in a screenshot; the user was asked to revoke it in BotFather.
- Changed: design §32.2 check 1. Files: Docs/technical-design.md, backlog.md.

## 2026-12-19: S28.1 Telegram feasibility on a test account (stage/s28-telegram)

- Asked: "start s28". Task 28.1 first: check the open points of design §32.2 on a real account before building.
- Done: `scripts/tg_probe.py` (standard library, long polling, prints no text, names, or token). The user connected `@eta_test_support_bot` to their own account (no Premium) for one test person, through the Telethon step in their own Terminal; then we ran eight steps together and disconnected.
- Results (`Docs/telegram-feasibility.md`): connecting and replying work without Premium; a connection must manage at least one chat; staff messages arrive with `from.id` = the account; the bot's own sends do not come back; inline button taps arrive as `callback_query`; mark as read clears the unread badge on Mac and phone and shows read ticks; MP3 and M4A play as voice notes; `file_id` reuse works; the first name is present; customer photo, sticker, and voice arrive as their kinds; after a disconnect, sends answer 400 `BUSINESS_CONNECTION_INVALID`.
- Decisions: buttons are on for Telegram (requirements TG-06 updated); `BUSINESS_CONNECTION_INVALID` maps to `TG_DISCONNECTED`. Open for S29 (futurework): how ETA's account connects without the Premium screens.
- Private test files (keys, state, field shapes) deleted after the test.
- Files: scripts/tg_probe.py, Docs/telegram-feasibility.md, Docs/technical-design.md (§32.2, §32.5, §32.6), Docs/messenger-support-v1-requirements.md (TG-06), CLAUDE.md, futurework.md, backlog.md.
- Next: S28.2 (migration 0013, config, log scrub).
- 2026-12-19, decision (user): for testing, the bot is connected with the one-time Terminal step; for ETA's real number, ETA takes Telegram Premium and connects the bot in the app. Removed from `futurework.md`; plan B4.2 and S29 step 2, design §32.2, and `Docs/telegram-feasibility.md` updated.

## 2026-12-19: S28.2 Telegram schema, settings, and secrets (stage/s28-telegram)

- Asked: "yes continue with s28.2".
- Done: migration `0013_telegram` adds `pages.channel` (`messenger` or `telegram`, default `messenger`), the `telegram_connections` table (Telegram's connection ID as a text key, user ID, account name, rights, status `waiting`, `approved`, or `ignored`, linked Page), and the job kind `tg_read`. Models match. Blocker kinds `TG_AUTH` and `TG_DISCONNECTED` stop only their own Page. Two new secrets, `telegram_customer_bot_token` and `telegram_webhook_secret` (Compose secrets; `scripts/dev-secrets.sh` makes the webhook secret and an empty token file). Telegram Business stays off until both are set (`settings.telegram_customer_on`). Log scrubbing already hides bot tokens; new tests prove it for the token and the webhook secret.
- Checks: 1,994 unit and integration tests pass, including the migration down and up and the models-match-migrations test.
- Files: migrations/versions/0013_telegram.py, app/db/models/pages.py, app/db/models/jobs.py, app/db/models/budget.py, app/budget/blockers.py, app/config.py, docker-compose.yml, scripts/dev-secrets.sh, tests/unit/test_config.py, tests/unit/test_dev_secrets.py, tests/unit/test_env_example.py, tests/unit/test_logging.py (new), tests/unit/test_db_models.py, tests/integration/test_schema.py, backlog.md.
- Next: S28.3 (the Telegram webhook, reading updates, and a fake Telegram for tests).

## 2026-12-19: S28.3 Telegram webhook intake (stage/s28-telegram)

- Asked: "yes continue with s28.3".
- Done: `app/telegram/parse.py` reads one update (business connection, business message, button tap) into the same event shape as Meta: customer text, attachments (any media, or new content kinds), staff messages (`echo_staff`, which takes the chat over), and the bot's own messages (`echo_bot`). Group chats, edits, deletions, service messages, and anything from a connection that is not approved are dropped unsaved. `app/telegram/connections.py` saves every connection as `waiting` (the admin's status is never changed by Telegram) and keeps the approved list in memory, reloaded like the Page list. `POST /webhooks/telegram`: 404 with no customer bot, 413 over 1 MB, 401 on a wrong secret, 503 when the database is down (Telegram retries), and a button tap is answered in the response body, so the webhook makes no outbound call. The customer's first name is stored from each message; no profile lookup is made for Telegram. The fake Telegram now has every send method, file uploads with `file_id`s, mark as read, and the webhook calls. Tests turn the customer bot on with fake secrets.
- Design §32.5 step 3: an unreadable update answers 200 (a resend would fail the same way); a text-less message with an unknown content field goes to staff.
- Checks: 2,029 unit and integration tests pass; coverage 98%.
- Files: app/telegram/__init__.py, app/telegram/parse.py, app/telegram/connections.py (new), app/webhook/main.py, app/meta/parse.py, app/intake/ingest.py, tests/fakes/telegram.py, tests/support/telegram.py (new), tests/conftest.py, tests/unit/test_telegram_parse.py (new), tests/unit/test_fakes.py, tests/integration/test_telegram_webhook.py (new), Docs/technical-design.md, backlog.md.
- Still to check on the real account (S28.9): that answering a button tap inside the webhook response works.
- Next: S28.4 (approve, ignore, remove a connection; pause the account when it disconnects).

## 2026-12-19: S28.4 Telegram connections: approve, ignore, disconnect (stage/s28-telegram)

- Asked: "yes continue with s28.4".
- Done (`app/telegram/connections.py`): **Approve** a waiting or ignored connection that is on and may reply. It makes the Telegram Page `tg:<account id>` (or brings a removed one back) with the built-in languages and a cap of 0 (`NO_CAP`), links the connection, and audits `page_add` and `tg_approve`. A newer connection of the same account replaces the old one on the same Page. **Ignore** a waiting connection: its messages stay unsaved, even when Telegram reports it again. **Removing** a Telegram Page sets its connection back to ignored. A connection that turns off or loses the right to reply opens `TG_DISCONNECTED` for its Page (paused, and the health alert names it). Turning the bot back on does not resume by itself: an admin resolves it on Spend, which first checks the account is connected with the right to reply.
- Wording: alerts and the Spend page explain `TG_AUTH` and `TG_DISCONNECTED`; both count as operational issues.
- Checks: 2,038 unit and integration tests pass; coverage 98%.
- Files: app/telegram/connections.py, app/pages.py, app/budget/blockers.py, app/alerts/wording.py, app/dashboard/spend.py, tests/support/flow.py, tests/unit/test_screens.py, tests/integration/test_telegram_connections.py (new), backlog.md.
- Next: S28.5 (sending replies through Telegram: text, buttons, pictures, videos, voice notes, and error handling).

## 2026-12-19: S28.5 Telegram sending (stage/s28-telegram)

- Asked: "yes continue with s28.5".
- Done: `app/telegram/client.py` sends as the business account (`business_connection_id`): plain text with `sendMessage` (no formatting), buttons as an inline keyboard (one per row, `BTN:<id>`), pictures with `sendPhoto`, GIFs with `sendAnimation`, videos with `sendVideo`, MP3 and M4A with `sendVoice`. `app/telegram/errors.py` turns Telegram's answers into the same results as Meta's: 429 waits at least `retry_after`; 401 pauses the account (`TG_AUTH`); 403 or a lost business connection pauses it (`TG_DISCONNECTED`); a refused `file_id` uploads the file again once; other 400s go to staff; 5xx or a timeout is unknown and never resent. Only Telegram's number and a short reason are stored.
- The send handler picks Meta or Telegram by the Page. A file is uploaded with its first send and its `file_id` kept for later replies. A later bubble waits once for a 429 of 5 seconds or less. No name lookup on Telegram (the name comes with each message).
- Design correction (§32.6, plan 28.5): Telegram cannot upload a file without sending it, so there is no warm-up job for a Telegram Page.
- Test helper fix: `flow.cleaned()` now deletes saved file copies before the Pages they belong to.
- Checks: 2,072 unit and integration tests pass; coverage 98%.
- Files: app/telegram/client.py, app/telegram/errors.py (new), app/sending/dispatch.py, app/sending/authorize.py, app/sending/media_upload.py, app/meta/errors.py, tests/integration/test_telegram_sending.py, tests/unit/test_telegram_send.py (new), tests/support/flow.py, Docs/technical-design.md, Docs/implementation-plan.md.
- Next: S28.6 (mark answered chats as read, so only chats for staff stay unread).

## 2026-12-19: S28.6 Mark answered Telegram chats read (stage/s28-telegram)

- Asked: "yes continue with s28.6".
- Done: `app/telegram/read.py`. When a Telegram reply is marked sent, the same transaction queues a `tg_read` job (`tg_read:<outbound id>`, `labels` queue). The job calls `readBusinessMessage` for the customer message that was answered, so the chat shows as read in the Telegram app. It does nothing when staff own the chat, when a newer customer message arrived (that one still needs an answer), when the account gave no right to mark as read, or when the reply answered a button tap. A failure retries with backoff for 10 minutes, then stops quietly; a bad token stops at once. Chats handed to staff are never marked read, so they stay unread for staff.
- Checks: 2,081 unit and integration tests pass; coverage 98%.
- Files: app/telegram/read.py (new), app/telegram/client.py, app/sending/reconcile.py, app/jobs/celery_app.py, tests/integration/test_telegram_sending.py, tests/integration/test_media.py, Docs/technical-design.md.
- Next: S28.7 (dashboard: Telegram accounts waiting with Approve and Ignore, the Telegram Page screen, the conversation hint, the 10 MB picture rule).

## 2026-12-19: S28.7 Dashboard for Telegram accounts (stage/s28-telegram)

- Asked: "yes continue with s28.7".
- Done:
  - **Pages:** a Channel column (Facebook or Telegram); "Labels set up" shows "Not used" for Telegram. A **Telegram accounts waiting** list shows waiting and ignored accounts with name, username, bot on, may reply, may mark as read, and last change. Admins get **Approve** (waiting or ignored) and **Ignore** (waiting); reps only see the list. New routes `POST /telegram/connections/{id}/approve` and `/ignore`.
  - **Telegram Page screen:** shows the bot on or off, may reply, and may mark as read (with a warning when missing). Hides the token, menu, ice breakers, start message, and "Set up labels and menu" (that route answers 404 for Telegram). Removal skips Meta and reminds the admin to remove the bot in the Telegram app.
  - **Conversation and queue:** a Telegram mark; the conversation says to open the chat in the Telegram app, where it is unread; labels and "Refresh name from Meta" are hidden, and the refresh route answers 400 for Telegram.
  - **Messages:** saving or copying a message on a Telegram Page refuses JPEG or PNG pictures over 10 MB (TG-06).
- Checks: 2,092 unit and integration tests pass; coverage 98%.
- Files: app/dashboard/pages_ui.py, app/dashboard/queue.py, app/dashboard/conversations.py, app/dashboard/templates/pages.html, page.html, conversation.html, queue.html, queue_rows.html, app/messages/versions.py, tests/integration/test_telegram_dashboard.py (new).
- Next: S28.8 (a tool to point Telegram at the webhook and check it, and the runbook).

## 2026-12-19: S28.8 Telegram webhook tool and runbook (stage/s28-telegram)

- Asked: "yes continue with s28.8".
- Done: `app/tools/telegram.py`. `set-webhook --url https://<hook host>/webhooks/telegram` checks the address (https, the Telegram path), then calls `setWebhook` with the secret, the five business update kinds, and at most 10 connections. `info` shows the address, waiting updates, update kinds, and the last error. Neither prints the token or the secret; a network error prints only its kind, since its text holds the address with the token. Both refuse to run without the customer bot settings.
- Runbook v1.9 (old copy `Docs/runbook.v1.8.md`): "Add a Telegram account" (once per install: the customer bot with Business Mode, the two secret files, the tunnel path `webhooks/telegram`, `set-webhook` and `info`; per account: connect in Telegram with reply and read rights, approve in the dashboard, set the cap, add messages, test), "What staff do with Telegram chats" (unread chats, Return to bot, never Telegram's own in-chat pause), the `blocker_active` alert row, and how to change the two new secrets.
- Checks: 9 new unit tests pass; the full unit suite passes in the commit hook.
- Files: app/tools/telegram.py, tests/unit/test_tool_telegram.py (new), Docs/runbook.md, Docs/runbook.v1.8.md.
- Next: S28.9 (the T23 acceptance test, then a scripted session on the test Telegram account).

## 2026-12-19: S28.9 part 1, acceptance T23 (stage/s28-telegram)

- Asked: "yes continue with s28.9".
- Done: `tests/acceptance/test_telegram.py` runs T23 against the whole app in Compose with the fake Telegram: a connection waits and saves nothing until approved, then starts paused (NO_CAP); a wrong secret saves nothing; a text gets its reply as the account with the first name from the message and buttons, then the chat is marked read; a button tap sends its message; an image, a voice note, a sticker, or a request for a person goes to staff with nothing sent and no read; staff typing in Telegram takes over, the bot's own message never does; a second reply sends files by `file_id`; a disconnect pauses only that account while the Facebook Page still answers; the customer bot token and webhook secret never appear in the logs. The 10 MB rule is in the dashboard integration tests. The test stack now sets the fake customer bot token and webhook secret.
- Checks: `make acceptance`: 33 passed.
- Files: tests/acceptance/test_telegram.py (new), docker-compose.test.yml.
- Next: `make ci`, then the scripted session on the test Telegram account with the user.

## 2026-12-19: S28.9 part 2, scripted session on the test account (stage/s28-telegram)

- Asked: "yes start it on my mac and lets test it" (the user chose a local run with a quick tunnel instead of the shared tunnel or the Oracle server).
- Done: the app ran on the Mac without the shared `cloudflared`, with a quick tunnel to the webhook; `set-webhook` pointed the test bot there; the user connected the bot with the Terminal step (one test person's chat) and approved the account in the dashboard. Steps A to I all passed (results in `Docs/telegram-feasibility.md`): greeting with name and buttons, buttons, both voice formats, a language switch, a customer photo and a request for a person handed off silently and stayed unread, a staff reply took over, Return to bot, a picture and a recording, and a disconnect that paused the account and resumed after approving the new connection. 7 replies, 7 read marks, no errors, no token in logs.
- Fixed from the session: turned-off connections are no longer listed under Telegram accounts waiting; the Spend refusal and the runbook say that a reconnected account must be approved again.
- Files: app/dashboard/pages_ui.py, app/budget/blockers.py, tests/integration/test_telegram_dashboard.py, tests/integration/test_telegram_connections.py, Docs/runbook.md, Docs/telegram-feasibility.md.
- Next: clean up the local test (disconnect the bot, remove its webhook, stop the local app and the quick tunnel, delete the private file), then the stage gate (code review, merge into main, tag `stage-28`).

## 2026-12-20: Greeting phrases, and S28 code on the Oracle server

- Asked: "why when i send ih, it get queued and when i said hii i gt the reply", then "yes add them to both telegram and facebook. then push it to orecal".
- Why: GREETING had no fixed phrase for that text, so Jev chose. "Hi" came back as medium suitability (MODEL_WEAK, to staff); "Hii" came back as high (GREETING sent).
- Local data only (no code change): GREETING on the Telegram account `tg:1246285709` and the Facebook test Page `1346657208541714` now has the fixed phrases hi, hii, hello, hey, and ayubowan (new versions saved through `save_version`). The Telegram account also got the Facebook test Page's 18 messages and language settings (translate-first left off).
- Oracle server: deployed `stage/s28-telegram` (e6da85d) with `scripts/oracle-deploy.sh`. Migration 0013 ran, and all services are healthy. Telegram stays off there (empty bot token). `https://hooks-test.etabets.com/webhooks/telegram` returns 404 until the other developers add that path to the tunnel. The Foundry Page on Oracle already has hi, hello, and hey (HELLO) and hii (WELCOME), so its messages were not changed.
- Next: the Cloudflare path for `/webhooks/telegram`; then put the bot token on the server, point the bot's webhook there, and set up the Telegram account's messages on Oracle.

## 2026-12-20: Plan for Messenger by browser (docs/messenger-browser-plan)

- Asked: Meta verification is not done, so use browser automation to read and reply in the Page's inbox until it passes. "lets do it with a plain script. first create a full plan. this is only for untill meta verification passes."
- Decisions (user, 2026-12-20): a plain Playwright script, not OpenClaw or Hermes; buttons become a numbered list, and the customer may type the number or the button's words; log in with an existing staff account (risk explained); a visible Chrome window on a normal computer; a handed-off chat is marked unread and gets the Human Needed label.
- Done: new `Docs/messenger-browser-plan.md` v0.1: a bridge program reads the Business Suite inbox and posts new bubbles to the webhook app; sends go through a command queue with a deadline, so the bridge only makes outgoing connections and can run beside the bot or apart from the Oracle server; bot and staff messages are told apart by the bridge's own sent list; new channel `fbweb`, table `fbweb_commands`, blockers `WEB_LOGIN` and `WEB_BROKEN`; heartbeat alert; tests with a fake inbox page; stages B5, S30 (12 checks first), S31; risks; how to remove it after verification. Requirements, design, and implementation plan are updated only after the user approves (S30.2).
- Files: Docs/messenger-browser-plan.md (new), CLAUDE.md, backlog.md.
- Next: the user approves or changes the plan.

## 2026-12-20: Browser plan v0.2, start check and random delays (docs/messenger-browser-plan)

- Asked: "after logged into staff account, can we set a button before answering to all customers, send a test reply to a chosen number and if it work then we can start the full automation. Also i need random delays between actions so it wont feel like an automation."
- Done: `Docs/messenger-browser-plan.md` v0.2. New §4.4: modes Off, Test, Live; every new login, restart, or login/screen blocker goes back to Test; in Test only a chosen chat is read and answered (Messenger has no phone numbers, so the admin picks a chat, such as a tester's account); **Send test reply**, then **Start full automation**, enabled only after a sent test reply in this login; **Stop** any time; chats that waited during Test are left to staff. New §5.4: random ranges for clicks, opening a chat, reading, typing (typing dots for a time that grows with length), between bubbles, between inbox checks, and short breaks every 20 to 40 minutes; settings per Page; zero in tests. Command deadline 45 s to 90 s. Schema, endpoints, dashboard, tests, S30 tasks, and S31 updated to match.
- Files: Docs/messenger-browser-plan.md, backlog.md.
- Next: the user approves or changes the plan.

## 2026-12-20: S30.1 checks, first day (docs/messenger-browser-plan)

- Asked: "yes approved, start s30.1 checks". The user confirmed Page 1078683011987726 is a test Page; the staff account's owner logged in and accepted the Page Contact terms; a tester sent and checked messages.
- Done: Chrome opened normally with its own profile (`secrets/fbweb-profile/`) and a local debugging port; `scripts/fbweb_probe.py` (throwaway) joins it with Playwright. Checks 2, 4, 5, 6, 7, 8, 10 pass; 1 and 3 pass after a restart; 11 partly. Key facts: rows carry a fixed customer id and the exact last-message time; bubbles carry Meta's message id; an open chat still turns unread on a new message, and opening does not mark it read; files need the Send button; MP3 and M4A arrive as voice messages; labels need the Page Contact terms once, then type and Enter adds (and creates) a label.
- Plan v0.3 with these changes. Results in new `Docs/fbweb-feasibility.md`.
- Files: Docs/fbweb-feasibility.md (new), Docs/messenger-browser-plan.md, scripts/fbweb_probe.py (new, throwaway), CLAUDE.md, backlog.md.
- Next: on 2026-12-21, checks 1 and 3 after 24 hours, 9 (a chat silent for 24 hours), and 12 (any Facebook warning). The Chrome window stays open on the Mac until then. Then S30.2.

## 2026-12-20: S30 started; S30.2 docs (stage/s30-fbweb)

- Asked: "we can do the tomorrow test later. just start what is left".
- Branch `stage/s30-fbweb` starts from the plan branch, which sits on `stage/s28-telegram`: the browser code builds on S28's channel column and is merged after S28.
- The next-day checks of S30.1 moved to `futurework.md` (before the S31 pilot).
- S30.2: requirements v2.12 (new §3.3 WEB-01 to WEB-08, T24, change list), design v1.42 (new §33, which makes the plan doc part of the design, and a §24 row), implementation plan v1.8 (B5, S30, S31). Old copies: `Docs/messenger-support-v1-requirements.v2.11.md`, `Docs/technical-design.v1.41.md`, `Docs/implementation-plan.v1.7.md`.
- Files: the three docs and their old copies, futurework.md, backlog.md.
- Next: S30.3 (migration 0014, secret setting, Compose port).


## 2026-12-20: S30.3 schema, secret, and port (stage/s30-fbweb)

- Done: migration 0014 (`pages.channel` allows `fbweb`; `pages.fbweb_mode`, `fbweb_test_psid`, `fbweb_session`, `fbweb_test_ok_at`, `fbweb_delays`; table `fbweb_commands` with kind and status checks and a waiting index). Models match. `FBWEB_SECRET` from `secrets/fbweb_secret.txt` (made by `scripts/dev-secrets.sh`; empty keeps the endpoints off). Compose publishes the webhook on `127.0.0.1:8001` only. New `app/fbweb/__init__.py` with `is_fbweb_page` and `uses_graph`: profile lookups, Meta file copies, and media warm-up now skip browser Pages as they skip Telegram Pages. Send results `auth` and `permission` on a browser Page open `WEB_LOGIN` and `WEB_BROKEN`.
- Tests: schema constraint and default tests, model DDL, env example, compose ports. Unit suite and the sending, media, and webhook integration tests pass.
- Files: migrations/versions/0014_fbweb.py (new), app/db/models/pages.py, app/config.py, app/fbweb/__init__.py (new), app/intake/ingest.py, app/sending/authorize.py, app/sending/dispatch.py, app/sending/media_upload.py, docker-compose.yml, scripts/dev-secrets.sh, tests/integration/test_schema.py, tests/unit/test_db_models.py, tests/unit/test_env_example.py, tests/unit/test_dashboard.py.
- Next: S30.4 (the bridge's endpoints, events, and heartbeat).

## 2026-12-20: S30.4 bridge endpoints, events, heartbeat, and modes (stage/s30-fbweb)

- Done: `app/fbweb/routes.py` on the webhook app under `/webhooks/fbweb/{page}/` (events, commands/next, commands/{id}/result, media/{id}, heartbeat; `X-Fbweb-Secret` checked, 404 when the secret is unset). `app/fbweb/events.py` turns read bubbles into intake events (`source_key = web:<mid>`; temporary ids skipped). `app/fbweb/commands.py`: the command queue (oldest first, never started after its deadline), results (a handoff mark is tried 3 times; `auth` or `permission` opens WEB_LOGIN or WEB_BROKEN and goes back to test), the heartbeat (a new session, a lost login, or a changed screen goes back to test and drops waiting work), and the dashboard actions (Start needs a test reply sent in this login and a fresh bridge; choose test chat; send test; delays). Migration 0014 also adds `pages.fbweb_state`. Pause help and alert wording cover WEB_LOGIN and WEB_BROKEN.
- Fixed while testing: the media endpoint used a loader option on a column query.
- Tests: new `tests/unit/test_fbweb_events.py`, new `tests/integration/test_fbweb_webhook.py` (26 tests). Unit 1,337 and integration 800 pass. The test database was re-migrated by hand for the changed 0014.
- Files: app/fbweb/commands.py, events.py, routes.py (new), app/webhook/main.py, migrations/versions/0014_fbweb.py, app/db/models/pages.py, app/db/models/budget.py, app/budget/blockers.py, app/alerts/wording.py, app/dashboard/spend.py, Docs/technical-design.md, tests/conftest.py, tests/unit/test_screens.py, the two new tests, backlog.md.
- Next: S30.5 (sending through the bridge in the send job).

## 2026-12-20: S30.5 sending through the bridge (stage/s30-fbweb)

- Done: new `app/fbweb/client.py`. A send adds a command and waits for the bridge's result: done gives the message id; not taken in time is cancelled and retried; taken with no result is uncertain (staff, never resent); a reset back to test hands off; a chat outside the mode is refused. Buttons become a numbered list (after a file, as `after_text` in the same command). The send job (`app/sending/dispatch.py`) picks the bridge for browser Pages.
- Decision (default, not asked): the worker stops a job after 45 s, so the plan's 90 s wait became 15 s to take a send and 25 s to finish it, and each wait inside a send is capped at 8 s (inbox checks and breaks may be longer). Plan updated.
- Tests: 13 new integration tests in `tests/integration/test_fbweb_webhook.py`, new `tests/unit/test_fbweb_send.py`. Unit 1,339 and integration 813 pass.
- Files: app/fbweb/client.py (new), app/fbweb/commands.py, app/sending/dispatch.py, Docs/messenger-browser-plan.md, tests/integration/test_fbweb_webhook.py, tests/unit/test_fbweb_send.py (new), backlog.md.
- Next: S30.6 (typed numbers and button words count as taps; the editor's length check with the list).

## 2026-12-20: S30.6 typed taps and the list length check (stage/s30-fbweb)

- Done: new `app/fbweb/taps.py`. On a browser Page, before the rules, a text turn that is only a list number (`1`, `1.`) or exactly one button's words (any language of the version sent) counts as a tap on the last reply the bot sent in that chat (`BTN:<id>`, every gate as a real tap). A number too big, or any other text, stays normal text. Messenger and Telegram Pages are unchanged. The editor checks, on browser Pages only, that text plus the numbered list plus the longest name fits 2,000 characters.
- Tests: 10 new in `tests/integration/test_decide.py`, 2 in `tests/unit/test_messages.py`. Unit 1,341 and integration 823 pass.
- Files: app/fbweb/taps.py (new), app/routing/decide.py, app/messages/validate.py, app/messages/versions.py, Docs/messenger-browser-plan.md, the two tests, backlog.md.
- Next: S30.7 (handoff marks and label, Return to bot, the browser-down alert, clean-up of old commands).

## 2026-12-20: S30.7 staff signal, browser alert, resume check, clean-up (stage/s30-fbweb)

- Done: a new handoff on a browser Page queues `mark_handoff` (mark unread + Human Needed label), but not for STAFF_TAKEOVER; resolving a handoff queues `label_remove`. New health rule `fbweb_down` (high): a browser Page in Test or Live whose bridge has not reported in 2 minutes; the alert names the Page only. WEB_LOGIN and WEB_BROKEN can be resumed only when the bridge reported in, logged in and fine, in the last 2 minutes. The daily purge deletes finished bridge commands older than 7 days.
- Tests: 5 new in `tests/integration/test_fbweb_webhook.py`; handoff unit fakes and the rule and purge lists updated. Unit 1,341 and integration 828 pass.
- Files: app/handoff/handoff.py, app/alerts/health.py, app/alerts/wording.py, app/budget/blockers.py, app/ops/purge.py, Docs/messenger-browser-plan.md, tests/integration/test_fbweb_webhook.py, tests/integration/test_ops.py, tests/unit/test_alerts.py, tests/unit/test_handoff.py, backlog.md.
- Next: S30.8 (the bridge program that drives Chrome).

## 2026-12-20: S30.8 the bridge program (stage/s30-fbweb)

- Asked: "yes go ahead with s30.8".
- Done: `app/fbweb/bridge.py` (settings, bot calls with the secret, random delays, the loop: heartbeat every 30 s with a new session id per start, commands first, then the inbox; breaks with the heartbeat going on; at most 20 sends a minute; `login` command; starts Chrome normally with its own profile and a local debugging port), `app/fbweb/inbox.py` (Playwright: rows, bubbles, open chat, type exactly with Shift+Enter for new lines, files with the Send button and the list after, Mark as Read after a reply, mark unread and add or remove the Human Needed label, mouse moved in small steps), `app/fbweb/selectors.py` (every screen part in one file), `app/fbweb/memory.py` (SQLite: row times, ids given to the bot, own texts for 15 minutes; `secrets/fbweb-memory.db`).
- Decisions (defaults, not asked): first look at a chat takes the customer's last run of messages and what follows; three missing screen parts in a row report `broken`; a command has a 22 s budget and the waits shrink to fit; the login is checked before opening a chat. Playwright 1.66.1 (the S30.1 version) added as a dev tool; coverage follows greenlets.
- Tests: new `tests/support/fbweb_inbox.html` (a fake inbox), `tests/integration/test_fbweb_bridge.py` (hidden Chrome), `tests/unit/test_fbweb_bridge.py`. Unit 1,350 and integration 848 pass; bridge 98%, inbox 95% covered.
- Files: app/fbweb/bridge.py, inbox.py, selectors.py, memory.py (new), pyproject.toml, uv.lock, Docs/messenger-browser-plan.md, the three test files, backlog.md.
- Next: S30.9 (dashboard screens and the runbook section).

## 2026-12-20: S30.9 dashboard and runbook (stage/s30-fbweb)

- Asked: "yes go ahead with s30.9".
- Done: Pages list shows the channel "Facebook (browser)" and a new **Add a Facebook Page (browser)** form (Page ID and name; it starts with NO_CAP and the browser off). The browser Page's screen has the **Start check** (Turn on (Test), choose the test chat from the chats the bridge saw, Send test reply with its result, Start full automation only after a sent test reply in this login and a fresh report, Stop, Turn off), **Browser status** (last report, logged in, state, last inbox read, replies in the last hour, last error) and **Random waits** (from and to per wait, defaults, Reset). Messenger-only parts are hidden (token, ice breakers, labels and menu setup, start message). Chats on a browser Page say to answer in Business Suite (unread, Human Needed label) and have no Meta labels or name refresh; the queue tags them. Removing a browser Page calls no Meta API.
- Runbook v1.10 (old copy `Docs/runbook.v1.9.md`): section 2 "Facebook by browser" (risk, install, login, add the Page, start the bridge, the start check, waits, what staff do, what to do on login needed, screen changed, or bridge stopped, and the switch when Meta approves); the `fbweb_down` alert row; the bridge secret in section 10.
- Tests: new `tests/integration/test_fbweb_dashboard.py` (9); the shared clean-up deletes bridge commands. Unit 1,350 and integration 862 pass.
- Files: app/dashboard/pages_ui.py, conversations.py, queue.py, templates/page.html, pages.html, conversation.html, queue_rows.html, app/fbweb/commands.py, Docs/runbook.md (+ v1.9 copy), Docs/messenger-browser-plan.md, tests/integration/test_fbweb_dashboard.py, tests/support/flow.py, backlog.md.
- Next: S30.10 (the scripted session on the test Page with the tester, acceptance T24, code review, merge and tag).

## 2026-12-20: S30.10 live session on the test Page, acceptance T24, code review (stage/s30-fbweb)

- Asked: "yes go ahead with s30.10", then during the session: the test reply was sent again on every refresh; "hi" went to the queue; the label was not added after a photo; a second customer got no reply ("fix it").
- Setup (dev stack on the Mac, no tunnel): the browser Page `fbweb:1078683011987726` "Test Page (browser)" with a 2 USD cap and the 17 test Page messages copied and on; the bridge on the open Chrome window.
- Live result: the start check, the test reply, greeting with the numbered list, a typed number, an image going to staff unread with the Human Needed label, Return to bot, Start (Live) and a second customer answered. The user confirmed: "label added now, everything works".
- Fixes from the session: Business Suite no longer puts the open chat in the address (click the row, read the open chat from its links); the label box is found by its placeholder and waited for; a chat changed in the last 10 s is read again (a photo's caption came later with the same time); before the first send to a chat its older messages count as seen (a test reply had handed this morning's sticker to staff, so "hi" went to the queue); a retried command's missing screen part counts once (one chat had paused the whole Page); the browser buttons on the Page screen redirect, so a refresh does not press them again (the tester got about 7 test replies). The "hi" in the queue after that was the Page still paused; resumed for the user.
- Code review (medium) fixes: a browser reply's bubbles each get their own run of the send job (a crash never resends); the 20-a-minute limit is checked before a command is taken; nothing is typed after the command's 22 s; handoff marks survive a reset; a command taken with no result is given up after 2 minutes (marks retried); a logout result is not "ready" until the bridge reports fine; "²", "①" and emoji-only texts are never a tap; label removal is checked; the list bubble after a file is remembered by its id; long texts are cut and one refused chat blocks no other; a Page answered through the browser cannot also be connected with its token. Deferred to futurework: confirming unsure sends by the echo, chunked body cap, an empty bridge secret by default.
- Tests: new T24 (`tests/acceptance/test_fbweb.py`, a fake bridge in the full test stack; the test stack gets `FBWEB_SECRET`), new `tests/integration/test_fbweb_sending.py`, more in the bridge, webhook, decide, pages and dashboard tests. Unit 1,350, integration 879, acceptance 40 pass, also after the review fixes.
- Files: app/dashboard/pages_ui.py, app/fbweb/bridge.py, commands.py, inbox.py, selectors.py, taps.py, app/ops/purge.py, app/pages.py, app/sending/dispatch.py, docker-compose.test.yml, tests (above), Docs/messenger-browser-plan.md, Docs/fbweb-feasibility.md, Docs/implementation-plan.md, futurework.md, backlog.md.
- Not done: merge into `main` and the `stage-30` tag wait for S28 to be merged (S30 is built on it).

## 2026-12-20: S28 merged into main

- Asked: "merge both" (S28 and S30).
- Done: S28 progress row set to done; merged into `main` with `--no-ff` and tagged `stage-28`. The full gate (unit, integration, acceptance T23) passed on this code, also inside the S30 branch. A separate `/code-review` of S28 was not run before the merge, because the user asked to merge now.
- Files: Docs/implementation-plan.md, backlog.md.

## 2026-12-20: S30 merged into main

- Asked: "merge both".
- Done: S30 progress row set to done; `main` (with S28) merged into the branch, the backlog conflict kept both sides; S30 merged into `main` with `--no-ff` and tagged `stage-30`. Branches `stage/s28-telegram`, `stage/s30-fbweb` and `docs/messenger-browser-plan` deleted (all contained in `main`).
- Files: Docs/implementation-plan.md, backlog.md.
