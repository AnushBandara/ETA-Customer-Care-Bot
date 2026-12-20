# Future work

Things to do or decide later. Add an item whenever the user says something can wait. When an item is done or decided, remove it here and log it in `backlog.md` (see `CLAUDE.md`).

Seeded on 2026-11-09 from the open items in the requirements (v2.1) and the technical design (v1.0).

## Decide later

| Item | Default until decided | Source | Added |
| --- | --- | --- | --- |
| Git identity and a remote for the repository | Local only, no remote. Commits use the global git identity (`anushka.bandara@lk.onsystechnologies.com`). Option: set `anushka.b@olee.ai` for this repository, and add a remote with hosted CI. | User, after S0 | 2026-11-09 |
| Remote staff access to the dashboard (from home or outside the office) | Office network only. Option: Cloudflare Access on a second tunnel hostname. | Design §25 | 2026-11-09 |
| External “dead-man” alert for when the machine or internet is down | None. Option: a free heartbeat service, which would be one more external service. | Design §17.4, §25 | 2026-11-09 |
| How long to keep chat text, names, and backups | Keep everything. The purge job is built but off. | Requirements §12, design §25 | 2026-11-09 |
| When to switch review from all replies to a sample | Review all replies. | REV-02, requirements §12 | 2026-11-09 |
| Confirm the success target numbers | Proposed targets in requirements §1. | Requirements §1 | 2026-11-09 |
| Turn-automation target | Set after the rules-only pilot gives a baseline. | Requirements §1 | 2026-11-09 |
| Definitions of “App Downloaded” and “Converted” | “Converted” label disabled. | LBL-01, requirements §12 | 2026-11-09 |
| Live USD cap, evaluation cap, and the admin who monitors and resumes | The system stays blocked (`NO_CAP`) until a cap is set. | BUD-01, requirements §12 | 2026-11-09 |
| Pilot model choice (Jev or a cheaper challenger) and final quality thresholds | Decided after evaluation in step 4. | RPL-04, EVAL-03 | 2026-11-09 |
| Staff coverage hours and the outage procedure | Not set. | Requirements §12 | 2026-11-09 |
| Sinhala and Singlish wording of the first messages | The client's templates in `seed/messages.yaml` (real link `https://www.etaplay.com`); the English versions and the Singlish of a few messages are drafts. Change any time in the dashboard. | User, B2 | 2026-11-10 |

## Do later

| Item | When | Source | Added |
| --- | --- | --- | --- |
| Fluent labels for the language detector's unclear turns (about 113 in the tune split) | Before switching a real Page to AI detection, or if the AI's answers look wrong in review. The staff reply's language separates Sinhala script from Singlish poorly, so only a fluent reviewer can say how often the AI is right on unclear turns. | S27 evaluation, design §29.5 | 2026-11-22 |
| Replace the ad's pre-filled opener with ice-breaker buttons | If step 1 confirms the opener comes from an ad template. | Requirements §1 evidence, BTN-02 | 2026-11-09 |
| Automatic Gateway spend reconciliation via API | If Vercel offers a usable usage API. V1 uses a manual weekly entry. | BUD-07, design §15.4 | 2026-11-09 |
| Check the ad referral and whether the opener is an ad template message (B3 item 10) | In the rules-only pilot (S20), from the first real ad messages, or with a small test ad on the test Page. | B3 | 2026-11-11 |
| Compare live Meta error codes with the documented ones (rate limit, outside the 24-hour window) | When the first real case appears; `outbound_messages.error_code` keeps it. | B3 | 2026-11-11 |
| Tune Jev to at least 90% right when it chooses (tune split only), a fluent check of about 100 held-out labels, and user approval of the thresholds | Before S22; `Docs/model-evaluation.md`. | S21 | 2026-11-11 |
| A separate live Vercel key with its own budget | Before the real Page; the dev demo reuses the eval key. | S21, BUD-07 | 2026-11-11 |
| Confirm the persistent menu shows in the Messenger app | Before S19's scripted session; the API confirms it is set. | B3 | 2026-11-11 |
| Evaluations screen in the dashboard | If staff start reviewing evaluations regularly. V1 uses an offline report. | Requirements §7 | 2026-11-09 |
| Self-hosted Langfuse (LLM tracing) | Deferred since v1.0. | Requirements v1.0 decisions | 2026-11-09 |
| A fluent person reviews the 400-case label sheet (`eval/data/labels.csv`); then tune language thresholds on the `tune` split and add synthetic edge cases (injection, payment, language switches, captions) | Before the model is tested in S21. The baseline so far uses automatic labels. | S17 | 2026-11-10 |
| More placeholders beyond `{first_name}` | Not in V1. | NAME-01 | 2026-11-09 |
| Name transliteration (for example, a Sinhala-script name in a Singlish reply) | Not in V1. Names are inserted as written. | NAME-02 | 2026-11-09 |
| Fluent-speaker review of the Singlish and English word lists (`app/routing/data/singlish.txt`, 521 tokens; then rerun `scripts/make_english_list.py`) and of the language thresholds | Before the rules-only pilot (step 3). | Design §9.4, §25, S7 | 2026-11-09 |
| Check that PostgreSQL and Redis can read the mode-600 secret files on the production host (Windows and WSL2). Loosen only if they cannot. On Linux (the Oracle server) they cannot: `scripts/oracle-deploy.sh` makes them 644 inside a 700 folder (2026-12-15). | S20 install | S0 code review | 2026-11-09 |
| Hosted CI (for example GitHub Actions running `make ci`) | If the repository gets a remote. V1 uses local `make ci` and a pre-commit hook. | User testing rule, plan §0.4 | 2026-11-09 |
| Cloudflare hostname `support-test.etabets.com` to `http://caddy:80` and the Access email login for the Oracle dashboard (runbook §12.1). Until then the dashboard opens only through an SSH link from the Mac (backlog 62). | When staff other than the developer need the dashboard. | User, 2026-12-15 | 2026-12-15 |
| The rest of the S30.1 browser checks: login and customer id after 24 hours, a reply to a chat silent for 24 hours, any Facebook warning over a day, and speed with five chats (`Docs/fbweb-feasibility.md`) | Before the S31 pilot on the real Page. | User, 2026-12-20 ("we can do the tomorrow test later") | 2026-12-20 |
| Browser Pages: let the bot's own echo confirm a send that ended "unsure" (today such a reply waits 2 minutes, then goes to staff, even though it was delivered) | If unsure sends show up often in the S31 pilot. Safe as it is: nothing is sent twice. | S30.10 code review | 2026-12-20 |
| Browser bridge endpoints: cap the body size of chunked requests too (now only by Content-Length), and create an empty `secrets/fbweb_secret.txt` by default so the endpoints stay off where no browser Page is used | Before S31 on the production host. | S30.10 code review | 2026-12-20 |
| Off-server copy of the nightly backups on the Oracle server | Backups stay on the server for now (design §30.2). | Oracle hosting, backlog 62 | 2026-12-15 |

## Outside V1 scope (possible later versions)

From the V1 exclusions in requirements §1:

- AI-generated customer replies
- Reading images (OCR), image classification, voice transcription, attachment downloads. **The user wants this later (2026-11-21):** the bot should understand customer voice notes, images and screenshots, and videos, and answer from the predefined messages. Payment proofs and receipts stay with staff. Until then, customer media is a silent handoff. Sending media in replies comes first (planned 2026-11-21).
- Outbound campaigns and proactive reminders
- Payments
- WhatsApp automation
- A custom agent inbox for replying from the dashboard
