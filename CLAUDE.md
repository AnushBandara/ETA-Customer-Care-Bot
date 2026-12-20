# ETA Customer Care V1: Messenger Support Agent

A bot for the Messenger inboxes of one or more Facebook Pages (each with its own messages, languages, and budget). It answers customers in Sinhala, Singlish, or English (admins can add languages) using **predefined messages that admins manage in a dashboard**, inserts the customer's first name where a message uses `{first_name}`, can attach pictures, videos, and voice recordings to a message, hands everything else **silently** to human staff, and sends **every automated reply to a review queue**. A monthly AI budget cap per Page stops that Page's automated replies when reached. Planned (S28, design §32): Telegram Business, where customers write to the business's Telegram number and a separate customer bot replies on behalf of that account; each connected account works like a Page.

**Stage:** S0 to S19, S21, S24 to S27, B2, and B3 are done (bootstrap, schema, test fakes, job system, handoff core, webhook intake, predefined messages core, text and language tools, rules routing, sending, labels and review, budget and blockers, model selection, dashboard foundation, dashboard screens, logging and alerts, ops tooling, evaluation tooling, full stack, Meta feasibility, end to end on the test Page). B1 (the user's account setup) is partly done: the test Meta app and Page, Telegram, the backup key, and the test tunnel on ETA's domain (`hooks-test.etabets.com`, 2026-11-23); business verification, the live tunnel (`hooks.etabets.com`), the host, and Vercel are still open. S21 is done: Jev (`typesafe-ai/jev-1.14.0`, Decisions API), cut-off 0.90, held-out 94.8% right when the model chooses, approved by the user (`Docs/model-evaluation.md`); the dev bot runs live with Jev on the temporary test Page (the user's demo is done, 2026-11-21). S24 (several Pages, added languages, design §26) is done. S25 (files in messages, design §27), S26 (translate first, design §28, off by default), and S27 (language detector per Page, design §29: word lists by default, or Jev when unsure or for every message) are done. AI requests carry no Gateway tags (each is billed). Next: **S28** (Telegram Business, needs B4.1: a test Telegram account and test customer bot), then **S29** (Telegram pilot, may go live before Facebook, user 2026-12-19); and **S20** (the real Pages), which needs B1.4 business verification and App Review, the live tunnel, the host, and a separate live key. Check the progress table in the implementation plan for the current stage.

## Read first

| File | What it is |
| --- | --- |
| [Docs/messenger-support-v1-requirements.md](Docs/messenger-support-v1-requirements.md) | Requirements, v2.11. Source of truth for *what* to build. Requirement IDs like MSG-02 and REV-01. |
| [Docs/technical-design.md](Docs/technical-design.md) | Technical design, v1.41. Source of truth for *how*: stack, schema, flows, tests. |
| [Docs/implementation-plan.md](Docs/implementation-plan.md) | Stage-by-stage build plan (S0–S23, B1–B3), progress table, stage gate, start prompt. **Follow it when building.** |
| [Docs/runbook.md](Docs/runbook.md) | Operator runbook: install, backups, restore, upgrade, outages, alerts, secrets. Written for a non-developer. |
| [Docs/meta-feasibility.md](Docs/meta-feasibility.md) | B3 results: what the real Meta platform does on the test Page (token permissions, labels, echoes, deep link, open items). |
| [Docs/meta-verification-guide.md](Docs/meta-verification-guide.md) | Step-by-step guide for ETA: business portfolio, Pages, domain, business verification, the production app in ETA's portfolio, website privacy pages, and App Review (B1.4). |
| [Docs/telegram-feasibility.md](Docs/telegram-feasibility.md) | S28.1 results: what Telegram Business does on a test account (no Premium needed, staff messages, buttons, mark as read, voice formats, disconnect). |
| [Docs/messenger-browser-plan.md](Docs/messenger-browser-plan.md) | Temporary plan (draft): answer the Facebook Page by driving Business Suite in Chrome until Meta verification passes (B5, S30, S31). |
| [Docs/fbweb-feasibility.md](Docs/fbweb-feasibility.md) | S30.1 results: what the Business Suite inbox allows a script to read and do (ids, unread, sending, files, labels). |
| [Docs/model-evaluation.md](Docs/model-evaluation.md) | S21 model evaluation: how it was measured (silver labels), results for rules, Jev, and a challenger, and what is next. |
| [backlog.md](backlog.md) | Log of everything done so far, newest last, plus next steps. |
| [futurework.md](futurework.md) | Ideas and decisions deferred to later. |

`Docs/*.v1.0-original.md`, `Docs/*.v1.1.md`, and other `Docs/*.v<version>.md` files are old versions kept as backups. Never edit them.

## Settled decisions (do not reopen without the user)

- Local only: Docker Compose on one Windows or macOS machine (Docker Desktop). Development is on macOS. Outbound traffic only to the Meta Graph API, Vercel AI Gateway, and Telegram (alerts with no customer data through the alerts bot; from S28, Telegram customer conversations through a separate customer bot, user 2026-12-19). Webhook comes in through Cloudflare Tunnel.
- Stack: Python 3.12, FastAPI (separate webhook and dashboard apps), Jinja2 + HTMX, Celery + Redis (broker only), PostgreSQL (system of record, including job state), Caddy for LAN HTTPS.
- Handoff is silent. No message to the customer.
- Every sent automated reply goes to the review queue. A sample mode exists for later.
- Admins add, edit, enable, and disable predefined messages. Changes are live at once, with automatic versions.
- Name: `{first_name}` placeholder from the Meta profile. A no-name version is required. Never sent to the AI or logs.
- Budget cap reached means **every** automated reply on that Page stops, including button and rule replies. One cap per Page; all Pages share one live AI key (user, 2026-11-21).
- Several Pages in one install, added by admins in the dashboard with encrypted tokens. Each Page has its own messages and languages (user, 2026-11-21).
- Buttons and exact rules first. The AI only *chooses* a message ID or `HANDOFF` and never writes text. A rules-only pilot comes before any model goes live.
- Product: the user asked to keep the documents product-neutral, with no gambling or compliance content. How-to answers about money (deposit, bank details, receipt, withdrawal, minimum, promo code, first-deposit bonus) are automated messages from the client's templates (user, 2026-11-11). Payment problems (money not received, receipt will not upload, failed withdrawal), refunds, disputes, complaints, and age questions go to staff.

## Working rules

- **Tests are mandatory:** every module gets unit tests. Anything touching PostgreSQL, Redis, Celery, or HTTP also gets integration tests. `make ci` (local CI) must pass before any stage tag or release. Ponytail never trims tests.
- **Building:** work one plan stage at a time, following its §0.2 rules and §0.3 gate (`make check`, `/code-review`, backlog entry, progress table, commit, `git tag stage-<N>`). The repository is local git only, with no remote.
- **Branches:** never commit to `main` (the pre-commit hook rejects it). Every piece of work gets its own branch from `main`: `stage/s<N>-<slug>` for a plan stage, `docs/`, `fix/`, or `chore/<slug>` for anything else. When its checks pass, merge it into `main` with `git merge --no-ff`, tag on `main` if it is a stage, and delete the branch.
- **After every task that changes something, append an entry to `backlog.md`**: date, what was asked, what changed, decisions with the user's answers, and files touched. Update its "Next steps" section.
- **When the user says something can be done or decided later, add it to `futurework.md`**, with the date and source. Remove it when it's done or decided, and log that in `backlog.md`.
- Keep the requirements and the technical design consistent. If a decision changes one, update the other, bump its version, and add a line to its change list (requirements §13, design §24).
- Before rewriting a document heavily, save a copy as `<name>.v<old-version>.md`. This folder is **not a git repository**, so there is no other undo.
- Write documents in plain, short sentences. **In chat, always explain things very simply** (the user asked for this for the whole project): short sentences, plain words, no code terms unless asked. Details go in the docs and backlog.
- Ask the user before choices that change the design. Use sensible defaults for the rest, and say what was assumed.

## Customer data (`Data/`)

- `Data/` holds a real Facebook Page export (JSON and HTML, 18–31 October 2026): 2,857 threads and 25,228 messages with customer names and photos. **It is personal data.** Never upload it, paste it into external tools, or publish it in artifacts or docs. Show only aggregates, with names replaced by `<name>`.
- Read it only with local scripts. Run Python with `-I`, and keep scripts out of `Data/`.
- The JSON text is UTF-8 that was read as Latin-1. Fix it with `s.encode('latin1').decode('utf8')`. Messages are in `Data/this_profile's_activity_across_facebook/messages/*/*/message_*.json`, and the Page's sender name is `ETA Games`.
- Key facts already found:
  - One Sinhala opener question starts 2,394 of 2,795 customer threads.
  - Customer media appears in 422 threads.
  - The Page uses the customer's name in 5,470 of its 14,341 text messages, usually first and as one name.
  - Sinhala text contains U+200B zero-width spaces.

## Environment notes

- Our test PostgreSQL is on port 55442: another project's container (`hayleys-test-pg`) uses 55432 and must not be stopped.
- A GateGuard hook asks for facts before the first Bash command and before the first edit of each file. Give them, then retry.
- The org restricts help to Olee AI work. This project is client work for Olee AI.
