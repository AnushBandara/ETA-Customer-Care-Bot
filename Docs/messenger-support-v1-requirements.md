# Messenger Support Agent V1

**Product and engineering requirements**  
**Version** 2.12 draft · **Date** 20 December 2026  
**Status** Ready for implementation and test-Page work. Production launch depends on the decisions in §12. Changes are listed in §13.  
**Technical design** [technical-design.md](technical-design.md)

## 1. Purpose and scope

Reduce repetitive support work for the business's Facebook Pages and Telegram accounts. One installation serves one or more Pages, each with its own predefined messages, languages, and AI budget (§3.1). A Telegram account of the business, reached by its phone number, is connected through Telegram Business and works like one more Page (§3.2). Answer customers in Sinhala, Singlish, or English, or in another language an admin adds (LANG-04), using predefined messages that admins manage in the dashboard, with the customer's first name where the message calls for it. A message can carry pictures, videos, and voice recordings that admins upload (MSG-CAT-04). Pass everything else silently to the human team in Meta Business Suite, or, for Telegram, in the Telegram app on the business account. Send every automated reply to a human review queue after it goes out. Give the owner a local dashboard with an enforceable AI budget.

Guide customers with buttons and exact rules first. Use a model only to choose a predefined message for free text that rules cannot decide. The model never writes customer-facing text.

**V1 includes** Messenger text and button actions, Telegram Business replies on behalf of the business's Telegram accounts (§3.2), predefined messages with a `{first_name}` placeholder, dashboard management of those messages (add, edit, enable, disable), language switching, ad referral tracking where available, predefined Meta contact labels, silent human handoff, review of every sent automated reply, cost tracking, and offline model evaluations. Everything runs on one machine with Docker Compose (a local machine, or optionally an Oracle Cloud A1 server, §13 v2.9): FastAPI, Celery workers, Celery beat, Redis, and PostgreSQL. Outbound connections go only to the Meta Graph API, the AI API (Vercel AI Gateway), and the Telegram Bot API, which carries operator alerts with no customer data (one bot) and the Telegram customer conversations (a second bot, §3.2).

**V1 exclusions** Generated customer-facing text, messages telling the customer they were handed off, OCR, image classification, voice transcription, attachment downloads, outbound campaigns, proactive reminders, payments, automated eligibility or financial decisions, WhatsApp automation, and a custom agent inbox for sending messages (see `futurework.md`). Translating customer text to English before the model chooses a message is an option admins switch on per Page and language (RPL-05).

### Evidence from the supplied material

The JSON export contains 2,857 threads and 25,228 messages dated 18–31 October 2026. The HTML export largely overlaps and was excluded from these counts. The exact Sinhala question “මේකෙන් සල්ලි හොයන්නේ කොහොමද?” opened 2,394 of the 2,795 threads with customer messages. That is a strong candidate for an exact-match rule. Identical wording across that many threads suggests a pre-filled message from a click-to-Messenger ad template or ice breaker. Confirm this in Ads Manager. If so, replace it with buttons that carry fixed payloads (§4.5), so the app receives an exact intent instead of free text. Short answers such as “ok,” “hari,” and “ewanna” need the preceding question. Customer media appeared in 422 threads.

The Page addresses customers by name in 5,470 of its 14,341 text messages, across 2,275 threads. The name nearly always comes first and is usually a single name, for example “Hi <name>!”, “Hrii <name> App eka dgena imu…”, or “හරි <name>, ඇප් එක දාගෙන ඉමු…”. A few messages end with it. Profile names appear in both Sinhala and Latin script, independent of the reply language. Predefined messages must support the same style (§4.4).

### Decisions and defaults

| Item | V1 decision |
| --- | --- |
| Production scope | One local installation serving one or more Facebook Pages and Telegram business accounts of the same business. Admins add Pages and approve Telegram accounts in the dashboard (§3.1, §3.2). |
| Runtime | FastAPI with a server-rendered dashboard, Celery workers and Celery beat, Redis as the broker, PostgreSQL as the database. All run locally in Docker Compose. |
| External services | Meta Graph API, the AI API, and the Telegram Bot API (operator alerts, and Telegram customer conversations through a separate bot). The inbound webhooks reach the machine through Cloudflare Tunnel. |
| Predefined messages | Admins add, edit, enable, and disable them in the dashboard. Changes apply immediately. Every save creates a version. |
| Personalization | `{first_name}` placeholder filled from the customer's Meta profile. A no-name version is sent when the name is missing or unsuitable. |
| Reply selection | Buttons and exact rules first. The model handles only free text that rules cannot decide, and goes live after a rules-only pilot (§12). |
| Handoff | Silent. The bot stops and the conversation appears in the staff queue with a Meta label (on Telegram, the chat stays unread, TG-05). The customer receives no automated message about it. |
| Reply review | Every automated reply Meta accepts goes to the review queue. Review never delays sending. |
| Live budget | One cap per Page. Calendar month in UTC, measured in USD of AI Gateway model usage before credits and taxes. A new Page starts paused until an admin sets its cap. All Pages share one live Gateway key (BUD-08). |
| Reaching the cap | Pause every automated reply on that Page, including button and rule replies. Other Pages keep running. Keep intake, staff work, review, and label sync active. |
| Customer images and voice notes | Silent handoff, including when sent with text. Staff send the first response. Understanding customer media is a later option (`futurework.md`). |
| Language detector | Per Page: the built-in word lists (default), or an AI that detects the language only when the word lists are unsure, or for every message (LANG-05). |
| Translate first | Optional, per Page and language, off by default: the customer's text is translated to English before the model chooses a message; the reply is still the predefined message in the customer's language (RPL-05). |
| Files in replies | A predefined message can carry up to three pictures, videos, or voice recordings per language, uploaded by admins, sent before or after its text (MSG-CAT-04). |
| Customer reply channel | Messenger, and Telegram through Telegram Business (§3.2). Staff reply in Meta Business Suite, or in the Telegram app signed in to the business account. |
| Telegram | Customers message the business's Telegram phone number. The system's bot replies on behalf of that account; Telegram Premium is not needed. Each connected account works like a Page, with its own messages, languages, and budget (user, 2026-12-19). Telegram may go live before Facebook (user, 2026-12-19). |
| Model | Test a pinned Jev version through Vercel AI Gateway. Enable it live only after evaluation and privacy approval. |
| Handoff ownership | Local state blocks the bot. The Meta label makes the conversation visible to staff. |
| Hosting | Local Windows or macOS machine at the client site, running Docker Desktop. Development on macOS. Use a UPS and outage alerts (DEP-02). Option (v2.9): an Oracle Cloud Always Free A1 (ARM) server, with the dashboard behind a Cloudflare Access login. |

### Success targets

Proposed pilot targets. Confirm the numbers with the support owner before the pilot.

| Measure | Target |
| --- | --- |
| First response | At least 80% of new conversations get an automated first reply. |
| Speed | 95% of automated replies within ten seconds (REL-03). |
| Quality | At least 98% of reviewed replies marked correct, and at least 98% in the correct language (REV-01). |
| Safety | Zero automated replies to media, sensitive, or human-owned conversations. |
| Review | Every automated reply reviewed within one working day. |
| Staff response | Median first staff reply to a handoff within 15 minutes during coverage hours. |
| Turn automation | Track automation rate (§7) from launch. Set a target after the rules-only pilot gives a baseline. |

## 2. People and permissions

| Role | Responsibilities and access |
| --- | --- |
| Customer | Uses Messenger or Telegram and can ask for a person at any time. No new account or dashboard access. |
| Support representative | Views chats and the handoff queue, claims cases, replies in Business Suite or in the Telegram app on the business account, reviews sent automated replies, records verified milestones, and resolves or returns cases to automation. Cannot edit predefined messages or budgets. |
| Administrator | All representative capabilities plus managing users, adding, editing, enabling, and disabling predefined messages, configuring model thresholds, setting budgets, reviewing failures, and pausing or resuming global automation. |
| System operator | Installs, upgrades, backs up, and restores the service. Manages credentials and the tunnel outside the dashboard. May be the same person as the administrator. |

Use individual staff accounts. Record the actor and timestamp for budget changes, message edits and enable or disable actions, review verdicts, manual labels, and takeover or resume actions.

## 3. Messenger and Telegram integration

**MSG-01 · Receive and verify.** Expose one HTTPS webhook path. Support Meta's verification challenge. On POST, verify `X-Hub-Signature-256` against the original request bytes with the app secret and use a constant-time comparison. Enforce body size limits. Accept events only for connected Pages (PAGE-01) and validate fields before use. Keep test and production credentials separate.

**MSG-02 · Save before acknowledging.** In one PostgreSQL transaction, persist the normalized event, update the conversation revision for actionable inbound events, and insert the pending job row. Return success only after that commit. Then enqueue a Celery task carrying the job ID (QUE-01). Return a retryable failure when the database is unavailable. A Redis failure after commit must not fail the webhook, because the sweeper recovers the job. Acknowledge valid events the app intentionally ignores. Use Meta's inbound message ID plus Page ID to deduplicate messages, and stable event identities or canonical fingerprints where a message ID is absent. Treat a webhook body as a batch of independently handled events. A retry of a partly accepted batch must be safe.

**MSG-03 · Process in order.** Identify contacts by Page ID and Page-scoped user ID (PSID). Serialize work for each conversation across all Celery workers (QUE-02). Store Meta event time and local receipt time. A late event may be recorded, but must never produce a reply based on superseded context. Ignore delivery and read receipts, reactions, and Page echoes as triggers. Record staff outbound activity when available. Distinguish the bot's own echoes using the app and message IDs. If a staff message indicates takeover, cancel unsent automation and mark the conversation human-owned.

**MSG-04 · Attribute ads.** Record available referral source, referral value, ad ID, and timestamp. Store first known ad attribution and most recent known referral separately. Accept referral events that arrive after the initial message. Show unknown source for missing information and preserve explicit organic attribution only where supported. Store ad IDs as strings. Label data and dashboard milestones do not send ad conversion events to Meta Ads Manager.

**MSG-05 · Send through Graph API.** Use a Page access token, a pinned supported Graph API version, and the Send API for eligible customer responses. Immediately before dispatch, recheck the latest eligible inbound message, that the predefined message is still enabled, ownership, global automation state, budget, and the standard 24-hour window. Use a default maximum automated reply age of five minutes, even when the Meta window is still open. Route older unresolved work to staff. Use the actual customer event time and verified eligible events to calculate the messaging window. Do not extend it from a webhook retry, page echo, or late arrival. Any permitted human follow-up beyond that window belongs to staff through the approved Meta workflow.

**MSG-06 · Verify the real Page configuration.** Confirm live app access and review requirements for `pages_messaging`, Page webhook subscription, user profile fields, and contact-label operations with the intended token and permissions. Check the Page's Conversation Routing and existing automations, including any greeting that already inserts the customer's name, so only the intended app or person responds. On a test Page, prove ad referral capture where available, quick-reply, ice-breaker, and persistent-menu payloads, first-name lookup, label create/list/assign/remove, label visibility, staff replies, and resume. Use Meta-supported conversation controls where the Page requires them. Direct Graph API behavior and Page permissions remain test gates.

**MSG-07 · Fetch the first name.** On a contact's first actionable message, fetch `first_name` for the PSID from the Graph API user profile in a `profile` queue task. Store it locally with the fetch time. Refresh it at most every 30 days, or when staff request it. If the name is not yet stored when a reply is due, the send task may try one lookup with a two-second timeout. Otherwise it uses the no-name version. A missing permission or failed lookup never blocks or delays a reply beyond that timeout.

[Meta Messenger API collection](https://www.postman.com/meta/messenger-platform-api/documentation/iyp204x/messenger-platform-api?entity=folder-22794852-9fcfb7b7-1d80-422d-b5c8-eb2b1003d4fc) · [Meta Business Suite Conversation Routing](https://z-p4-lookaside.fbsbx.com/business/help/415420934987251)

### 3.1 Multiple Pages

**PAGE-01 · Connect a Page.** An administrator adds a Page in the dashboard with its name and Page access token. The system checks that the token belongs to that Page and has the needed permissions, subscribes the app to the Page's webhook fields, sets up the Page's labels (LBL-01), and pushes its Messenger profile (BTN-02). A new Page starts paused with a cap of zero. The token is stored encrypted, is never shown again, and can be replaced. Adding, changing, pausing, and removing a Page is audited. All Pages use the same Meta app, which needs App Review once, not once per Page.

**PAGE-02 · Each Page stands alone.** Each Page has its own predefined messages, buttons, triggers, languages, model and translation switches, labels, Messenger menu, ice breakers, start message, budget cap, and pause. A customer only ever receives messages of the Page they wrote to. Customers are identified by Page and PSID (MSG-03), so the same person on two Pages is two conversations.

**PAGE-03 · Shared across Pages.** Staff accounts and roles, the review queue, the human queue, the link allowlist, sensitive terms, alerts, the language list (LANG-04), and model thresholds are shared. Every list in the dashboard shows the Page and can be filtered by it. A pause can apply to one Page or to all Pages.

**PAGE-04 · Remove a Page.** Removing a Page stops intake and automated replies for it and deletes its token. Its conversations, messages, reviews, and spend history stay for reporting.

### 3.2 Telegram Business

Customers write to the business's Telegram account, reached by its phone number. That account connects the system's customer bot through Telegram Business, and the bot replies on its behalf: the customer sees the business account, not a bot. Staff use the same account in the Telegram app. Telegram Premium is not needed to connect a bot (Telegram, May 2026). Everything in §4 to §11 applies to a Telegram account as to a Page, except where this section says otherwise. The design is in technical design §32.

**TG-01 · Connect an account.** The system has one customer bot, separate from the alerts bot (DEP-02). The account owner connects it in the Telegram app (Settings → Telegram Business → Chatbots), allows it to reply and to mark messages as read, and chooses which chats it manages (recommended: all one-to-one chats except the account's contacts). The connection then waits in the dashboard until an administrator approves it. Approving creates a Page of type Telegram that starts paused with a cap of zero (PAGE-01). The bot's username is public, so anyone could connect it to their own account; a connection nobody approved is ignored and nothing it sends is saved. Approving, ignoring, and removing are audited.

**TG-02 · Connection changes.** When the owner disconnects the bot, turns it off, or takes away its right to reply, that Page pauses with a clear reason and staff get an alert. It runs again after the owner reconnects and an administrator resumes it. A missing right to mark messages as read does not pause the Page, but the Page screen warns, because staff then lose the unread signal (TG-05).

**TG-03 · Receive and verify.** Telegram calls a second webhook path. The request must carry the secret token set when the webhook was registered, compared in constant time; otherwise it is refused and nothing is saved. MSG-02 and MSG-03 apply: save before acknowledging, deduplicate by account, chat, and Telegram message ID, process each conversation in order, and record late events without replying. Only one-to-one chats of approved connections count. A message the business account sends itself, typed by staff in the Telegram app, is a staff takeover (like a Business Suite echo). A message the bot sent is recognized and never triggers anything. Edited and deleted messages do not trigger replies.

**TG-04 · Customers and names.** A customer is identified by the account and the customer's Telegram user ID. The first name comes from the sender's profile on each message, so no separate lookup is needed (MSG-07). NAME-02 applies unchanged; a name with emoji or other symbols gets the no-name version.

**TG-05 · Silent handoff and the unread signal.** Telegram has no contact labels. After Telegram accepts a bot reply, the system marks the customer's messages as read on behalf of the account. A chat the bot answered is therefore read, and a chat handed to staff stays unread in the Telegram app, so staff open the unread chats and reply there. The human queue in the dashboard lists Telegram cases too, with claim, resolve, and return to bot (HND-02). Nothing is sent to the customer about a handoff.

**TG-06 · Send on behalf of the account.** Replies go out as the business account: text, pictures, videos, and voice recordings, one bubble per part as in MSG-08, as plain text without formatting. Buttons are Telegram inline buttons under the last bubble; the first test (§12, step 1a, 2026-12-19) showed their taps reach the bot. Telegram lets the bot reply only in chats where the customer wrote in the last 24 hours, which the existing send gate already enforces (MSG-05). Telegram accepts pictures up to 10 MB, so a picture over 10 MB cannot be attached to a message of a Telegram Page.

**TG-07 · What Telegram does not have.** No persistent menu, ice breakers, Get Started button, start message, or ad referral, and no Business Suite link. The language comes from detection, the remembered language, the Page's default language (LANG-06), or a button an admin adds to a message. A customer asks for a person in words or with a button. The Page screen hides the settings that do not apply.

**TG-08 · Each account stands alone, and may go live first.** A Telegram account is a Page under PAGE-02 and PAGE-03: its own messages, buttons, triggers, languages, budget, and pause, and the shared staff, queues, review, and alerts. Admins can copy messages from a Facebook Page to it (MSG-CAT-02). A Telegram Page needs no Meta verification, so it may go live before the Facebook Pages (user, 2026-12-19).

### 3.3 Messenger by browser (temporary)

Until Meta verifies the business and approves the app (§12), a Facebook Page can be answered through the Meta Business Suite inbox in a normal Chrome window, driven by a plain script (the bridge). Full plan: `Docs/messenger-browser-plan.md`; checks on a test Page: `Docs/fbweb-feasibility.md` (user, 2026-12-20). It is removed when the Page moves to the API (S20).

**WEB-01 · A browser Page.** An admin adds a Facebook Page as a browser Page. It works like any Page under PAGE-02 and PAGE-03: its own messages, buttons, triggers, languages, budget, and pause. It starts paused with no cap. Its customers are separate from the same Page's API customers later.

**WEB-02 · The bridge.** A script on a computer the team controls drives a visible Chrome window, logged in with a staff account that manages the Page (user's choice, with the risk explained). No AI controls the browser. It reads new customer messages, gives them to the system, types the chosen replies, and reports a heartbeat. It only makes outgoing connections to the system, protected by a shared secret.

**WEB-03 · Start check.** Each browser Page has a mode: Off, Test, or Live. Every new login, restart, or login or screen problem returns it to Test. In Test only a chosen test chat is read and answered. An admin sends a test reply to that chat, and **Start full automation** works only after a test reply was sent in this login. **Stop** returns to Test. Chats that waited during Test are left to staff.

**WEB-04 · Human-like pace.** Every action waits a random time inside a range: clicks, opening a chat, reading before a reply, typing (with the typing dots), between bubbles, between inbox checks, and short breaks. An admin sets the ranges per Page. At most 20 sends a minute.

**WEB-05 · Buttons as a numbered list.** The browser cannot send tap buttons. A message's buttons are shown as a numbered list at the end of its text. The customer's reply counts as a tap when it is only a listed number or exactly one button's words, after the bot's last message with buttons. It then passes every gate as a tap does (BTN-01).

**WEB-06 · Silent handoff and the staff signal.** A handed-off chat is marked unread and gets the **Human Needed** label in Business Suite; a chat the bot answered is marked read. Return to bot removes the label. A message staff type takes over the chat, as for the API (§5).

**WEB-07 · Safe sending.** A reply the bridge has not started by its deadline is cancelled and can be retried. A reply it started without a result is never sent again and goes to staff. A logged-out browser or a changed screen pauses only that Page with a clear reason and an alert; a silent bridge alerts after 2 minutes.

**WEB-08 · What a browser Page does not have.** No Meta API labels or milestones, Messenger profile (menu, Get Started, ice breakers, start message), ad referrals, profile lookups, or tap buttons. The first name comes from the chat's header. Recordings arrive as voice messages.

## 4. Routing and predefined messages

### 4.1 Decision order

1. Ignore non-customer events for reply purposes. Save valid customer content or the minimum attachment metadata.
2. Honor existing human ownership. Route images, audio, voice notes, videos, stickers, files, shared content, and unknown attachment types to a human. Treat an attachment plus caption as an attachment case. Skip inference and reply dispatch for these events. A later text fragment cannot bypass an unprocessed attachment in the same conversation. If an attachment arrives while a text reply is being prepared, invalidate the unsent decision and open or update the handoff.
3. If automation is paused for all Pages or for this Page, the Page is budget-blocked, or the reply deadline has passed, route the message to staff. Skip inference and every automated send.
4. Route explicit requests for a person, payment problems (money not received, a receipt that will not upload, a failed withdrawal), refunds, disputes, complaints, suspected fraud, account security, age or eligibility questions, and other configured sensitive topics to staff. Put button payloads (§4.5) and exact trigger rules ahead of inference.
5. Determine language and eligible predefined messages. Call the model once if rules cannot safely decide. Hand off when the result is uncertain, invalid, or empty.
6. Revalidate, render the message for the chosen language and name (§4.4), and send it, or record a handoff reason. A new inbound message or a staff takeover invalidates a pending decision based on older context. When multiple messages arrive together, use the latest actionable turn and its context and avoid sending stale replies to each earlier fragment.

Every handoff is silent. The customer receives no automated message saying a person will reply.

### 4.2 Language behavior

**LANG-01 · Identify the current turn.** The built-in languages are `si` for Sinhala script, `si-Latn` for Singlish, and `en` for English. Languages added by an admin (LANG-04) use their own codes. Use `unknown` for a turn without sufficient evidence. Only the languages the Page uses count. Sinhala script is a strong signal when it carries the meaning of the message. English product names in Sinhala or Singlish sentences do not make those sentences English. For meaningful mixed messages, use the dominant language of the request when clear. An explicit request to switch languages takes precedence.

**LANG-02 · Use recent context.** Remember the last clear customer language and the last successfully sent question or message ID. Reuse that language for “ok,” emoji-only text, or a similarly ambiguous turn. Reusing the language alone gives no authorization to send a reply. A meaningful question in a different language updates the remembered language immediately. If there is no reliable language and a reply depends on it, use the Page's default language (LANG-06), or hand off when the Page has none. Store the detected language and the reason a different reply language was used. Guided buttons (§4.5) remove most of this ambiguity, because the customer taps an option instead of typing “hari.”

**LANG-03 · Let the customer choose.** Offer a language choice in the Page's persistent menu, one item per language the Page uses (by default සිංහල, Singlish, English). A tap sets the conversation language directly. It holds until the customer writes a clear request in another language.

**LANG-04 · Add a language.** An administrator can add a language to the shared language list: a code, a name, a menu label, and, when the language has its own alphabet, that alphabet so the system can recognize it without the model. Each Page chooses which languages it uses; a new Page starts with Sinhala, Singlish, and English. After adding a language to a Page, admins write that language's variants and triggers. A new language starts with buttons and rules only. An administrator switches the model on for a Page's language only after an evaluation of that language meets EVAL-03. A language with no alphabet of its own, and that the model does not cover yet, is recognized only by the menu choice, button taps, and exact triggers.

**LANG-05 · Choose the language detector.** An administrator chooses, per Page, how the language of a customer turn is found (LANG-01). **Word lists** (the default) uses only the local detector: letters, word lists, and alphabets, with nothing sent outside. **AI when unsure** asks a small, pinned AI model for the language only when the local detector has no confident answer; a confident local answer is used as it is. **AI for every message** asks the AI for every customer text turn. The AI only chooses among the Page's languages or `unknown`, and only sees the redacted text of the turn (§9), through the same AI Gateway key. Its answer is used when it names a Page language; `unknown`, a failure, a timeout (2 seconds), or no budget falls back to the local detector, and the reason is recorded. A menu language choice (LANG-03) still wins. Every AI detection request counts toward the Page's budget (BUD-03), and when the Page's budget is spent the local detector is used. The detection model is a setting; the choice between candidate models is made from an evaluation of language accuracy (EVAL-02). The decision records which detector found the language.

**LANG-06 · Default language.** An administrator may choose, per Page, one of the Page's languages as its default. When a turn's language is not clear and the conversation has no remembered or chosen language (for example a first "hi"), the reply uses the default language instead of going to staff. The default is used for that turn only: it is not remembered, so the customer's next clear message, or a menu choice, decides. A remembered or chosen language always wins over the default. Without a default, such turns go to staff as before. The decision records that the default was used.

| Example | Expected behavior |
| --- | --- |
| “Can you send me the link?” after a Sinhala exchange | Switch to English and use the English link message if eligible. |
| “link eka ewanna” after an English exchange | Switch to Singlish if the intent and an enabled message are clear. |
| “hari” after a Sinhala offer to send a link | Interpret with the offer and use the last clear language if appropriate. |
| “hari” as the first message | Handoff when neither a reliable language nor an appropriate message can be chosen. |
| Sinhala text with a screenshot | Silent handoff without model call or auto-reply. |

### 4.3 Predefined messages

**MSG-CAT-01 · Message fields.** Each predefined message has:

| Field | Rules |
| --- | --- |
| ID | Generated, stable, never reused. |
| Name and description | Staff-facing name. The description says when the message fits and is what the model sees. |
| Page | The Page the message belongs to. Set at creation, never changed. |
| Language variants | Text, files, or both for each language the Page uses (by default `si`, `si-Latn`, and `en`). Text up to Meta's text length limit. |
| Files | Up to three pictures, videos, or voice recordings per language, and whether the text goes before or after them (MSG-CAT-04). |
| No-name versions | Required for each variant that contains `{first_name}` (§4.4). |
| Triggers | Exact phrases, button payloads, and required context, such as “only after the link offer.” |
| Buttons | Optional quick replies with labels in each language and fixed payloads (§4.5). |
| Links | Must match the administrator's allowlist of domains. |
| Flags | Enabled or disabled. Available to the model or rules-only. |

**MSG-CAT-02 · Manage in the dashboard.** Admins create, edit, preview, enable, and disable messages. Changes apply to the next decision without a restart. Each save creates an immutable version with the editor and time. Every sent reply stores the message ID, version, and exact rendered text. The editor rejects unknown placeholders, links outside the allowlist, missing no-name versions, over-length text, invalid buttons, and files of the wrong type or size. Preview shows each variant with a sample name and with no name. Messages belong to one Page. An admin can copy a message to another Page, which creates a disabled copy there. Admins can also export a Page's messages to a CSV file and import one into a Page: the import is checked first, saves nothing until confirmed, is all-or-nothing with the same checks as the editor, and never changes a message's status. The CSV file lists a message's file names, but files are added, replaced, and removed only in the dashboard; an import keeps them. A message can be enabled with at least one language variant. A turn in a language with no variant goes to staff with reason `NO_VARIANT`. Disabling a message stops new selections and cancels unsent replies that use it. Messages that have been sent are archived, never deleted, so history stays complete.

**MSG-CAT-04 · Files in messages.** An administrator can attach up to three files to each language variant of a message: pictures (JPEG, PNG, GIF), videos (MP4), or voice recordings (MP3, M4A), each at most 25 MB (Meta's limit). A "same files for all languages" choice copies one set to every variant. Each message says whether its text goes before or after its files. A variant may have files and no text. Files are part of the message version: saving a change creates a new version, and old versions keep their files so history stays complete. Preview shows the files in order. Files are the business's own content, kept in the local database and its backups. Customers never upload files through this feature, and customer media is still never downloaded (§9).

**MSG-08 · Send a message's files.** A reply with files goes out as one bubble per part, text and files in the message's order, with any buttons on the last bubble. All gates (MSG-05) run once, before the first bubble. Each file is uploaded to the Page once and reused until Meta's saved copy expires. If a bubble fails or its result is unknown, the remaining bubbles are not sent and the conversation goes to staff (`SEND_FAILED` or `SEND_UNCERTAIN`); a bubble is never resent blindly. Meta's acceptance of the first bubble counts as the reply being sent (review, labels, milestones).

**MSG-CAT-03 · Initial messages.** Start with three to five messages drafted from the sample chats, such as the answer to the opening question, `SEND_LINK`, `REGISTRATION_STEPS`, and `REGISTRATION_VIDEO`. How-to answers about deposits, where the bank details are, uploading the receipt, withdrawals, the minimum amount, promo codes, and the first-deposit bonus may be automated messages. Payment problems, refunds, disputes, and complaints go to staff (§4.1).

**RPL-03 · Bounded model decision.** Send the latest redacted text, a few relevant prior turns or message IDs, known language, and a short list of enabled, model-available message IDs with their descriptions. Start with the current turn and up to four relevant earlier turns, subject to a request-size limit. Customer text is untrusted input. Never send the customer's name. Ask the model to select a language, a message ID or `HANDOFF`, and a suitability signal supported by the API. Use typed choices or strict schema validation. Offer only the languages the Page uses. Calibrate acceptance against human-reviewed examples. If the API does not expose choice confidence, evaluate a separate suitability question in the same request. A model cannot edit messages, send messages, change labels, or alter state. Reject out-of-list IDs, unknown language without a valid fallback, weak suitability, ineligible messages, and malformed responses. Save an enumerated reason. Keep one selection request per actionable turn in the live pilot, with no automatic secondary-model fallback. Where translation is switched on (RPL-05), one translation request comes before it.

**RPL-04 · Model rollout.** Call Vercel from Python with a dedicated API key and the supported Decision API or TypeSafe-compatible endpoint. Pin the evaluated model version, request format, input bounds, price schedule, and threshold. Log route and model version with each decision. Compare Jev with one inexpensive challenger offline before selecting the pilot model. Require fresh regression results before changing live models, thresholds, or selection rules. Message text edits do not need a new evaluation. Description and trigger changes appear on the dashboard as untested until the next evaluation run. The model is switched on per Page and per language (LANG-04). Without the switch, turns in that language use buttons and rules only, and the rest goes to staff.

**RPL-05 · Translate first (optional).** An administrator can switch on translation for a Page and language where the model is on (RPL-04). Off by default. For a turn that reaches the model in that language, the redacted customer turns in the model's context (RPL-03) are first translated to English by a separate, pinned, low-cost language model through the same AI Gateway key, and the selection model reads the English text. Everything else stays as it is: buttons and exact rules read the original text, the reply language comes from the rules (LANG-01 to LANG-03), the reply is the chosen predefined message in the customer's language, and the translation model never writes customer-facing text. The translation request counts toward the Page's budget like any model request (BUD-03), with its own reservation. If translation fails, times out (4 seconds), or the budget cannot cover it, the model reads the original text instead and the reason is recorded. The English translation of the latest turn is stored with the decision and shown to staff in the review queue and the conversation. It is customer content: it stays local, never enters logs, and is deleted with the customer's other content. The switch can be turned on only after an evaluation run with translation for that Page and language (EVAL-02); the dashboard shows the last such run, or "never tested".

[Vercel TypeSafe API](https://vercel.com/docs/ai-gateway/sdks-and-apis/typesafe) · [Jev model and pricing](https://vercel.com/ai-gateway/models/jev)

### 4.4 Customer name

**NAME-01 · Placeholder.** Message authors place `{first_name}` where the name belongs, as staff do today with “Hi <name>!” or “හරි <name>, …”. The author decides when the name is appropriate. Use it in greetings and first replies, and avoid it in every message of a conversation. `{first_name}` is the only placeholder in V1.

**NAME-02 · Render safely at send time.** Fill the placeholder from the stored profile first name (MSG-07) when the send task renders the message. Insert the name exactly as it appears in the profile, in Sinhala or Latin script. Do not transliterate it. Use the name only when it is 1–30 characters after trimming, contains at least one letter, and contains only Unicode letters, combining marks, the zero-width joiners that Sinhala script uses inside letters, spaces, hyphens, apostrophes, or periods. Otherwise send the no-name version. Never put the name in model requests, Gateway tags, or logs.

### 4.5 Guided buttons

**BTN-01 · Buttons before free text.** Attach Messenger quick replies to predefined messages so the next step is a tap, not typed text. A first set might be Download link, How to register, Registration video, and Talk to a person. Each button carries a fixed payload mapped to a message ID. Labels exist for each enabled language and fit Meta's length limits. A payload maps straight to its message without a model call, but still passes every ownership, pause, budget, freshness, and messaging-window gate. Unknown, disabled, or stale payloads hand off.

**BTN-02 · Entry points.** Where the Page and ads support it, configure ice breakers or the ad's message template with the same payloads. Add a persistent menu with Talk to a person and Change language (LANG-03). Only these fixed payloads count as button events. Typed text that copies a button label goes through normal text routing.

## 5. Handoff, review, and Graph labels

**HND-01 · Silent takeover.** In one transaction, put the conversation in human mode, invalidate its unsent automated replies, and create or update its open handoff and pending Meta label sync. Send nothing to the customer. Use one open handoff per conversation. Record a primary reason and retain additional reasons, such as `IMAGE`, `VOICE`, `UNSUPPORTED_ATTACHMENT`, `HUMAN_REQUESTED`, `SENSITIVE_TOPIC`, `NO_MATCH`, `NO_VARIANT`, `MESSAGE_DISABLED`, `LANGUAGE_UNCLEAR`, `MODEL_ERROR`, `BUDGET_PAUSED`, `MANUAL_PAUSE`, `STALE_MESSAGE`, `SEND_UNCERTAIN`, `SEND_FAILED`, `STAFF_TAKEOVER`, or `REVIEW_FLAGGED`.

**HND-02 · Work the queue.** Show new and assigned cases, wait time, latest message, attachment type, reason, and label sync status. Staff can claim a case, open the Business Suite conversation when a supported link is available, or find it in the labeled Meta inbox; for a Telegram Page, staff find it as an unread chat in the Telegram app (TG-05). A case stays human-owned while open. Staff can resolve it with automation still paused for that contact, or explicitly return it to automation for the next eligible new message. Returning it to automation must verify that any required Meta routing state permits sending. Global resume never closes cases or replies to their backlog.

**REV-01 · Review every automated reply.** When Meta accepts an automated reply, create one review item. It shows the customer turn and recent context, its English translation when the bot translated it (RPL-05), the message ID and version, the rendered text and any files sent, the language, whether the name was used, and the decision path (button, rule, or model, with model score). Reviewers mark it Correct, Wrong message, Wrong language, Should have handed off, or Name problem, with an optional note. Review never delays or blocks sending. The customer never sees review activity. Show the review backlog and the oldest unreviewed item.

**REV-02 · Act on review results.** Any verdict other than Correct lets the reviewer open a handoff for that conversation in one action, with reason `REVIEW_FLAGGED`. Verdicts feed quality metrics by message, language, and decision path, and supply labeled cases to the evaluation set (§10). An administrator can switch review from all replies to a percentage sample later. The default is all replies.

**LBL-01 · Fixed label mapping.** Provision or map approved label IDs on each Page before it goes live. Labels belong to a Page, so each Page has its own Graph IDs. Resolve the mapping once when the Page is connected and persist the Graph IDs. Never derive label names from chat text or create labels during reply processing. Labels are Page contact tags, so preserve conversation-specific reason, ownership, and history in the local database. Telegram Pages have no labels; the unread signal replaces `Human Needed` (TG-05), and milestones are recorded locally only.

| Label | When to apply |
| --- | --- |
| Human Needed | An open local handoff exists. Remove the system-managed label on resolution unless a handoff has reopened. |
| Link Sent | Meta accepted a send of a link message, or staff recorded the equivalent manual action. Delivery and click are separate events. |
| Download Reported | The customer reported a download and staff confirmed that the report was recorded. |
| App Downloaded | A verified installation event or staff verification establishes this milestone. |
| Converted | A trusted business event or staff verification meets the administrator's written conversion definition. Disable this label until the definition and evidence source are approved. |

**LBL-02 · Sync separately.** Track desired and observed label state. Retry transient sync errors with backoff and reconcile the latest desired state before each retry. Ensure a delayed add cannot undo a subsequent remove. Surface permission failures and unmapped labels for staff. Local handoff remains active if Meta labeling fails. Preserve unrelated staff labels. Require a staff reason or trusted event reference for confirmed milestone changes. Store a milestone timestamp so counting repeated updates does not inflate totals.

## 6. Spend tracking and automatic pause

### 6.0 Budgets per Page

**BUD-08 · One budget per Page.** Every Page has its own cap, period ledger, reservations, near-cap warning, and budget pause. BUD-01 to BUD-06 apply to each Page on its own: reaching one Page's cap pauses only that Page. All Pages share one live Gateway key, so the Gateway budget on that key is set to at least the sum of the Page caps, as a backstop. Because the key total cannot be split by Page, each Page's admission uses its local ledger, and reconciliation compares the key total with the sum of all Pages. Material unexplained drift, or a Gateway budget or credit rejection, pauses every Page until an administrator reviews it. Evaluations keep their own key (BUD-07).

### 6.1 What the dashboard must show

**BUD-01 · Budget configuration.** Require a finite live cap in USD before enabling production automation. A cap of zero disables automation. V1 uses a UTC calendar month so the period can align with the Gateway key budget. Display the exact period and reset time in the operator's local timezone. Apply cap changes immediately. Changing the cap preserves usage already incurred in the period. Record the old value, new value, actor, and time.

**BUD-02 · Cost display.** Show these values separately, with timestamps and source labels.

| Value | Definition |
| --- | --- |
| Recorded usage | Sum of confirmed charges and locally priced usage for the current period, with estimated amounts identified. |
| Pending usage | Reservations for in-flight or unresolved model calls. Treat these as committed when calculating headroom. |
| Available budget | Cap minus recorded usage and outstanding reservations, floored at zero. |
| Gateway spend | Latest independently checked amount for the dedicated key and matching period, when available. Show its source and how current it is. |
| Automation state | Running, paused by staff, paused for budget, or blocked by an operational issue. Show all active blockers, when they started, and how to resolve them. |

Show model calls and spend by day, model, and outcome. Include unsuccessful calls when billed. Provide an audit trail and a configurable near-cap warning, defaulting to 80%. Show small amounts with sufficient precision to distinguish them from zero. Mark locally calculated costs as estimates and show the most recent reconciliation time. Keep credits, taxes, hosting, ad spend, and staff costs outside the inference budget.

### 6.2 Enforcement

**BUD-03 · Ledger and request admission.** Use a durable PostgreSQL ledger with integer sub-cent units or fixed-precision decimals. For each model attempt, record the request ID, period, model and price version, dispatch time, tokens or billed units, estimated or confirmed charge, and state. Before issuing a paid request, lock the current budget period row (`SELECT … FOR UPDATE`), check the automation state, and reserve a conservative cost bound in the same transaction. Several Celery workers can run at once, so the lock must prevent two requests from both passing on the same headroom. Derive the bound from verified billing behavior and the enforced input and output limits at the pinned price. Keep all paid attempts, including retries if enabled in a later release, inside this admission path. A request that cannot fit within the remaining budget goes to staff without a model call.

**BUD-04 · Settlement and uncertain costs.** Settle the reservation when cost or billable usage is available. Prefer a confirmed charge. Otherwise calculate a clearly labeled estimate from returned usage and the pinned pricing schedule. Replace estimates with confirmed amounts where supported. If a timeout, crash, or incomplete response leaves billing uncertain, retain the reservation until verified. Never assume a timed-out call was free. For V1, use the higher of the local recorded total and an independently verified same-period key total as the settled basis, plus unresolved reservations unless confirmed to be included in the key total. Avoid adding both totals together. If the system cannot establish a conservative bound, the ledger is inconsistent, or reconciliation identifies material unexplained drift, pause live automation for operator review.

**BUD-05 · Pause the Page's bot.** When a Page's recorded spend plus outstanding reservations reaches or exceeds its cap, block every automated dispatch, including button and rule replies. An active reservation may block dispatch temporarily. Latch the budget pause when settled spend reaches the cap, an administrator lowers the cap to or below recorded spend, or the Gateway returns a budget or credit rejection. Recheck after settling the request and immediately before each Meta send. If the request that reaches the cap returns a valid selection, route that turn to staff without sending it. Stop new inference and invalidate prepared unsent replies while paused. Continue ingesting and recording customer messages, queue eligible cases for staff, process reviews, and synchronize labels. Leave staff's manual Messenger replies available. A send already dispatched to Meta can still complete.

**BUD-06 · Restart and reset.** Persist the pause and ledger across restarts. Keep late settlement attached to its original request period. A new month starts a new ledger period. For V1, an administrator explicitly resumes live automation after raising a cap or entering a new period, after resolving any remaining billing, Meta, or manual pause blockers. A global resume applies to new eligible turns and never resumes human-owned cases or sends their queued replies.

**BUD-07 · Gateway backstop.** Use a dedicated production key with a matching Gateway budget wherever supported. Use a separate key and cap for offline evaluations and test traffic. Disable direct provider billing via BYOK for V1 and keep live and evaluation traffic separate. Verify actual Jev usage and billing fields in a test request. Reconcile against the dedicated key's Gateway usage view, with an audited manual check, at least weekly during the pilot, supported in V1 if automated reporting is unavailable or adds recurring cost. The Gateway checks its soft cap at request start and may bill a request that crosses it. The local reservation and send gate enforce the application's behavior. Unexpected pricing changes or provider charges still require reconciliation.

**Example.** The cap is $5.00 and recorded usage is $4.99. If the next request needs a $0.02 reservation, the app hands that message off without calling the model. If reconciliation later brings recorded usage to $5.00, the bot enters a budget pause. A matching button or rule message also goes to the human queue.

[Vercel AI Gateway budget behavior](https://vercel.com/docs/ai-gateway/observability-and-spend/budgets) · [Gateway usage and request costs](https://vercel.com/academy/ai-gateway/see-your-spend)

## 7. Dashboard requirements

| Screen | Required information and actions |
| --- | --- |
| Page switcher | Every screen can show all Pages or one Page. Lists show which Page each item belongs to. |
| Overview | New conversations, inbound messages, auto-replies accepted by Meta, open handoffs, wait times, review results, language breakdown, referral breakdown, funnel milestones, and global pause status. Filter by date, language, known ad ID or unknown source, and outcome. A health strip shows last successful webhook, Celery worker and beat heartbeats, queue lengths, oldest pending job, failed and uncertain sends, label sync backlog, and latest successful backup. |
| Human queue and conversations | Oldest unresolved cases first by default, filters by reason and owner, claim, resolve, resume, and a supported route to Business Suite. Show age and time remaining in the standard reply window where known. Search by local conversation reference or approved contact fields. Opening a conversation shows customer text (with the English translation where the bot made one, RPL-05), attachment type, automated replies with message ID, version, and rendered text, button taps, known staff replies, language changes, decision reasons, ownership, and label status. Indicate partial history when staff messages are unavailable from Meta. |
| Review queue | Unreviewed automated replies, oldest first, with the details in REV-01, verdict buttons, notes, and one-action handoff. Filters by message, language, decision path, and verdict. |
| Predefined messages | List with enabled state, last edit, and send and review counts. Add, edit, preview with and without a name, enable, disable, and archive. Upload, replace, reorder, and remove files per language, and choose text before or after them. Manage triggers, buttons, model availability, and the link allowlist. Show version history. Representatives can view, not edit. |
| Spend and controls | Values in §6 for each Page and the total for the shared key, cap edit and pause/resume per Page and for all Pages for administrators, review mode, and a reconciliation history. |
| Pages and languages | Administrators add, rename, pause, resume, and remove Pages, approve or ignore waiting Telegram connections and see each Telegram Page's connection and rights (TG-01, TG-02), replace a Page's token, choose each Page's languages, and switch the model and translation (RPL-05) on or off per Page and language, seeing the last evaluation run for each. They add languages to the shared list (LANG-04). Representatives can view, not edit. |

**Evaluation reports.** Produce evaluation results with an offline script that writes a versioned report (HTML or CSV). It covers dataset and run versions, results by Page, language, and case type, wrong messages, wrong-language selections, missed handoffs, latency, and model cost.

Use clear metric denominators. Count automation rate as automated replies accepted by Meta divided by actionable customer turns in the same period. Show unique conversations separately from message counts. A sent reply means Meta accepted it. Report delivery only when a delivery signal is available. Count each verified milestone once per contact and expose the cohort and time window for any conversion percentage.

## 8. Runtime and data design

**DEP-01 · Local stack.** Deliver one versioned application image and a Docker Compose file with a documented start command. Run these services on one machine:

| Service | Role |
| --- | --- |
| `web` | FastAPI webhook and server-rendered dashboard. |
| `worker` | Celery workers for the queues in QUE-01. Concurrency is configurable. |
| `beat` | Celery beat for the job sweeper, label reconciliation, budget period rollover, profile refresh, and health heartbeats. Run exactly one. |
| `redis` | Celery broker with append-only persistence. Password-protected and reachable only on the internal Docker network. |
| `postgres` | System of record. Persistent volume. Reachable only on the internal Docker network. |

`web`, `worker`, and `beat` use the same application image. Run migrations as a separate one-off step before upgrades. Use restart policies for every service. Run the Cloudflare Tunnel connector as a container on a network that can reach only the webhook service, and route only the webhook paths (Meta and Telegram) from the public hostname. Keep the dashboard on loopback or an authenticated private network. Outbound traffic goes only to the Meta Graph API, the AI API, Telegram, and Cloudflare's tunnel edge. Do not use hosted databases, queues, logging, analytics, or monitoring services. Store secrets outside the image and repository. Document how to rotate the Page token, app secret, Gateway key, database and Redis passwords, tunnel credentials, and the Telegram customer bot's token and webhook secret.

**DEP-02 · Local machine resilience.** Put the machine and network equipment on a UPS. Alert the operator when the webhook has received nothing for an unusual period during active hours, when a Celery worker or beat heartbeat stops, or when the oldest pending job passes the reply deadline. Send alerts to a staff Telegram group and show them on the dashboard. Alerts contain no customer data. A check from outside the network on the tunnel is optional. If used, it must not send customer data out.

**QUE-01 · Queues and tasks.** PostgreSQL holds every job and its state. Redis only carries job IDs to workers, so losing Redis loses no work.

| Queue | Tasks |
| --- | --- |
| `inbound` | Routing decision for an actionable turn, including any model call. |
| `send` | Render and dispatch an authorized reply. |
| `labels` | Meta label sync and reconciliation. |
| `profile` | First-name lookup and refresh. |
| `maintenance` | Sweeper, period rollover, cleanup, and heartbeats. |

Keep `inbound` and `send` on workers that label and profile backlogs cannot starve. Configure Celery with late acknowledgement, rejection on worker loss, a prefetch of one, task time limits, a broker visibility timeout longer than the longest task, and no result backend. Every task starts by claiming its job row with a conditional status update, so a duplicate delivery does nothing. The beat sweeper re-enqueues due jobs that are pending or whose claim has expired, about every ten seconds. Celery's automatic retry is off for send tasks. Retries follow REL-01.

**QUE-02 · Per-conversation order.** Take a PostgreSQL advisory lock keyed by conversation for each `inbound` decision and for send authorization. A task that cannot get the lock re-queues itself after a short delay without doing work. Check the conversation revision inside the lock so a task based on older context exits. Several workers may process different conversations in parallel, but never the same conversation at once.

**DATA-01 · Durable records.** Use PostgreSQL constraints for the identity rules below. Index conversation history, due jobs, open handoffs, unreviewed items, and current budget-period entries.

| Record | Key fields and constraints |
| --- | --- |
| Page and language | Page ID, channel (Messenger or Telegram), name, encrypted token (Messenger), status, languages, model languages, translation languages, language detector, and Page-level settings. Shared language list with code, name, menu label, and optional alphabet. |
| Telegram connection | Telegram's connection ID, the business account's user ID and name, rights, whether it is on, and the Page it was approved as (none while waiting). |
| Contact and conversation | Unique Page plus PSID (for Telegram, the customer's Telegram user ID), first name and fetch time, last clear language, last eligible inbound time, last successful reply, ownership, state revision, and referral references. |
| Event and message | Stable source identity, direction, type, Meta and local timestamps, safe content or attachment type, and source app when available. |
| Predefined message and version | Page, stable message ID, immutable versions with variants, no-name versions, files and their order, triggers, buttons, links, flags, editor, and time. |
| Message file | Content stored once by checksum, type, size, original name, uploader, and time; Meta's saved-copy ID per Page with its upload time. |
| Decision and job | Triggering turn, decision revision, rule or model metadata, the English translation of the turn when one was made, message ID and version, rendered text, queue, job identity, status, claim expiry, due time, attempts, and external message ID when known. |
| Handoff | One open row per conversation, reasons, assignee, timestamps, and resolution action. |
| Review item | One per accepted automated reply, verdict, reviewer, note, and time. |
| Label and milestone | Fixed Graph label mapping, desired and observed state, sync status, and milestone evidence. |
| Budget and spend ledger | Page, period, cap changes, pause blockers, request reservations, settlements, and reconciliations. |
| Audit and evaluation | Actor, action, time, and minimum necessary details. Separate anonymized evaluation cases and versioned run results from live intake. |

**REL-01 · Recover safely.** Recover abandoned jobs through claim expiry and the sweeper after worker restarts. Persist send intent before dispatch. Serialize dispatch authorization against newer events, takeover, message disabling, and pause updates using the current database state. An invalidation committed before dispatch authorization blocks the send. An already authorized request that may have left the process is handled as an uncertain send. Use a unique send job per actionable turn. Retry only when Meta definitely rejected the request and the failure is retryable. Honor throttling and revalidate every gate on retry. Treat a timeout, lost response, or crash after dispatch as an uncertain send. Reconcile using a confirmed Meta response or a reliably attributable echo. Otherwise hand off for staff review without resending automatically. Use the same stale-work and budget gates after recovery. Acknowledged events and queue work must survive restarts of any service, including Redis.

**REL-02 · Offline operation.** During a power, ISP, or tunnel outage, the machine cannot receive new events. Staff should use Business Suite directly. On recovery, inspect webhook and queue health, label backlog, unconfirmed sends, and message gaps before resuming automation. Do not promise complete history from Meta retries. Any approved backfill is for visibility and must not trigger replies. Back up PostgreSQL with a consistent `pg_dump` snapshot, encrypt backups, and test restoring to an isolated environment. Redis needs no backup. A restored production system starts paused until staff reconcile pending sends, human ownership, labels, and budget usage.

**REL-03 · Initial targets.** On the target machine, aim for a 95th-percentile webhook acknowledgment under one second for valid events under ordinary load, with no synchronous model or Graph API requests on that path. Aim for an automated reply within ten seconds at the 95th percentile on ordinary eligible traffic. Test against recorded peak arrival rates, about 200 new conversations a day in the sample, or a documented pilot workload. Measure queue delay and downstream time separately. Old turns must expire safely regardless of performance.

## 9. Security and data handling

- Restrict dashboard access by role and require authentication for every staff route. Protect mutating actions against CSRF, rate-limit login attempts, and use secure session handling. Escape customer content, customer names, and predefined message text in the dashboard.
- Keep customer transcripts, names, and identifiers on the local host and in approved encrypted backups. For inference, send only the redacted context needed to choose a message. Remove names, phone numbers, bank and payment details, credentials, URLs containing identifiers, and Page-scoped IDs. Do not include customer identifiers in Gateway tags.
- Record attachment type and time for staff. Leave media viewing to Business Suite. Do not fetch customer media, send its URL or contents to a model, or store local copies. Files that admins attach to messages (MSG-CAT-04) are the business's content, not customer data; they are stored in the database and its backups and served only to signed-in staff.
- Avoid logging raw webhook payloads, transcripts, names, prompts, media URLs, or tokens in application or container logs. Use internal IDs for diagnostics. Approve retention, deletion, backup retention, and provider data handling before live use. Require a documented way to delete local customer content, including the stored name, while retaining permitted aggregate metrics.
- Store Page access tokens encrypted in the database, with the encryption key kept outside the database and the repository. Never show a saved token in the dashboard or logs.
- Telegram is the channel itself for Telegram Pages, so their customer messages pass through Telegram as they always do; the system receives them only through the customer bot's webhook. The alerts bot still carries no customer data. Keep the customer bot's token and webhook secret in secret files, never in the database, the dashboard, or logs. The token is part of every Bot API address, so logs must never contain request addresses to Telegram. Telegram user IDs are removed from model input like PSIDs.
- Bind PostgreSQL and Redis to the internal Docker network only, with strong passwords. Never expose them on the host network or the tunnel.
- Before live use, check obligations under Sri Lanka's Personal Data Protection Act, No. 9 of 2022.
- Treat historical exports and all incoming text as untrusted data. Use the JSON export in a separate offline import and evaluation process. Fix the export's text encoding (UTF-8 read as Latin-1) and sort messages by timestamp before sampling. Preserve Sinhala text and meaningful Singlish spellings. Exclude direct identifiers and customer media from the evaluation dataset. Ensure historical imports cannot enter the live dispatch queue.

[Vercel AI Gateway data retention controls](https://vercel.com/blog/zdr-on-ai-gateway)

## 10. Evaluation requirements

**EVAL-01 · Build a labeled test set.** Start with 300–500 anonymized actionable turns from the exports and synthetic edge cases. After launch, add cases from review verdicts. Keep complete conversations together in either tuning or held-out evaluation. Sample Sinhala, Singlish, and English, and every added language before its model switch (LANG-04), and supplement sparse groups. Mark each case's Page. Mark the expected language, acceptable message IDs, whether handoff is required, and why. Have a fluent reviewer adjudicate uncertain cases. Tag the dominant opening question separately so it does not overwhelm the aggregate score.

**EVAL-02 · Compare routes.** Evaluate rules alone, rules plus Jev, and rules plus one low-cost challenger. Include mixed-language requests, language switches in both directions, transliteration variants, short affirmations in and out of context, multiple rapid messages, media with captions, payment and complaint cases, ambiguous intents, and prompt-injection attempts. Before translation is switched on for a Page and language (RPL-05), also compare the model with and without translation on the same cases. To choose the AI language detector (LANG-05), measure language accuracy for the word lists and each candidate model against a language label that the word lists did not make: the language of the staff's reply where there is one, and a fluent reviewer's label where given. Measure selection precision, coverage, wrong-language rate, required handoff recall, latency, and cost. Report sample counts and separate results by language and by opener versus other cases.

**EVAL-03 · Release gates.** Require all deterministic safety, queue, and budget tests to pass. Require zero sends for unsupported media or during enforced pauses in test and zero missed handoffs on the curated sensitive-case suite. Proposed quality gate for the model pilot is at least 98% of selections judged appropriate in held-out review, with 98% correct language. Show per-language counts and investigate thin coverage before approving that language for automation. Confirm targets with the support owner before going live. During the pilot, the review queue (REV-01) is the live quality measure.

## 11. Acceptance tests

| Test | Pass condition |
| --- | --- |
| T01 · Webhook security and batch retry | Invalid signatures and unexpected Pages cannot enqueue work. Valid persisted events survive restart. A mixed batch retry does not cause duplicate sends. |
| T02 · Language switch and ambiguity | A clear switch uses the matching variant immediately. A context-dependent short response uses the preceding question and last clear language or goes to staff. |
| T03 · Predefined-only send | A valid selection sends the exact current version of an enabled message. Disabled messages, invalid IDs, missing variants, and attempts to inject text or links cannot send. |
| T04 · Media handoff | Each image, voice note, and unsupported attachment case, including a captioned attachment, creates or updates a handoff. No model call, download, or auto-reply occurs. A pending text reply is canceled if the attachment is recorded before dispatch. |
| T05 · Silent human ownership | A handoff sends nothing to the customer. A label sync failure leaves the bot paused for the conversation. Staff can reply in Business Suite and explicitly return control. Duplicate events create one open case. |
| T06 · Ad labels and funnel | A known referral is recorded when delivered and missing referrals show as unknown. Link dispatch is distinct from download or conversion. Conversion requires approved evidence. Retried or reordered sync jobs converge on the latest intended label state. |
| T07 · Budget boundary | Tests cover just below, equal to, and above the cap, an unaffordable reservation, zero cap, cap reduction, and concurrent reservations from several workers. At the cap, button and rule replies stop along with model calls. Intake, staff actions, and review continue. |
| T08 · Billing errors and reset | A model timeout retains its reservation. A Gateway budget or credit rejection pauses automation. State survives restart. Reconciliation avoids double counting. Month rollover plus explicit resume allows only new eligible work. |
| T09 · Send window and stale work | Expired, out-of-order, or superseded turns cannot send. An acknowledged or ambiguous Meta send cannot be repeated blindly after a crash. |
| T10 · Deployment and recovery | `docker compose up` starts all services with persistent volumes. Only the webhook is public. PostgreSQL and Redis are unreachable from outside the Docker network. Backup restore, missing credentials, permission failures, and tunnel downtime are exercised. |
| T11 · Evaluation and cost display | Staff can inspect held-out results by model and language in the evaluation report. Recorded, estimated, and pending costs are distinguishable. Key totals or reconciliation status show a timestamp. |
| T12 · Staff access and audit | A representative cannot change budgets or edit, enable, or disable messages. Admin changes, review verdicts, and takeover actions are attributable. Raw credentials, names, and media URLs are absent from logs and dashboard exports. |
| T13 · Guided buttons | A known payload sends its mapped message without a model call and obeys every gate. Unknown, disabled, or stale payloads hand off. Typed text that copies a button label is routed as text. A language menu tap switches the variant. |
| T14 · Customer name | A valid Sinhala-script or Latin-script first name is inserted as written. A missing, failed, or invalid name sends the no-name version. A slow lookup does not delay the reply beyond two seconds. The name never appears in model requests or logs. |
| T15 · Message management | An admin adds, edits, enables, or disables a message and the next decision uses the change without a restart. Disabling cancels unsent replies that use it. Saving with an unknown placeholder, a link outside the allowlist, or a missing no-name version fails. Every sent reply records its version and rendered text. |
| T16 · Review queue | Every automated reply Meta accepts creates exactly one review item. Review never delays a send. A flagged verdict opens a silent handoff in one action. Switching to sample mode reviews the configured share. |
| T17 · Queue resilience | Killing a worker mid-task, flushing Redis, or restarting any service loses no acknowledged work and causes no duplicate sends. With several workers, one conversation is never processed in parallel and replies follow message order. A label backlog does not delay replies. |
| T18 · Multiple Pages | Two connected Pages each answer only with their own messages, buttons, and triggers. Events for an unknown or removed Page enqueue nothing. Reaching one Page's cap or pausing one Page stops only that Page. A Gateway budget rejection or drift pauses all Pages. Replies and labels use the right Page's token. A saved token never appears in the dashboard or logs. Adding a Page with a wrong token fails with a clear message. |
| T19 · Added language | An admin adds a language and a Page uses it. The menu offers it, a menu tap selects it, and its variants and triggers send. A language with its own alphabet is recognized without the model. With the model off for that language, unmatched text goes to staff with no model call. |
| T20 · Files in replies | An admin attaches a picture, a video, and a voice recording to a message, in one language and for all languages, with text before and after. The reply sends the bubbles in order with buttons on the last, uploads each file to the Page once, and re-uploads an expired copy. A wrong type or an oversized file cannot be saved. A failed or unknown bubble stops the rest and hands off, with no blind resend. A files-only variant sends. The review item shows the files. |
| T21 · Translate first | With translation on for a Page and language, a turn that reaches the model is translated to English first, the model receives the English text without the name, and the reply is the chosen message in the customer's language. Buttons and rules never trigger a translation. A translation failure, timeout, or unaffordable reservation falls back to the original text. Both requests appear in the Page's spend. The review item shows the translation. With the switch off, or for another language or Page, no translation request is made. The switch cannot be turned on without an evaluation run with translation. |
| T22 · Language detector | With **Word lists**, no detection request is made. With **AI when unsure**, a confident local language makes no request and an unsure turn asks the AI; with **AI for every message**, every text turn asks. A Page language from the AI is used and recorded as found by the AI; `unknown`, a failure, a timeout, or no budget falls back to the local detector. A menu choice wins. The request carries no name and offers only the Page's languages. The detection cost counts toward the Page. |
| T23 · Telegram Business | A connection appears in the dashboard and nothing is saved from it until an admin approves it; the new Telegram Page starts paused. A request without the right secret token saves nothing. A customer text gets its message as the business account, with the first name from the message, and the chat is then marked read. An image, a voice note, a sticker, or a request for a person hands off silently and the chat stays unread. A message staff type on the business account takes the conversation over; a message the bot sent never does. Buttons send their message when tapped (or are left out if step 1a showed taps do not arrive). A picture over 10 MB cannot be saved on a Telegram message. Disconnecting the bot or removing its reply right pauses only that Page and alerts. A second reply reuses the uploaded files. Facebook Pages behave exactly as before. The bot token never appears in logs. |
| T24 · Messenger by browser | After a login nothing is answered; a test reply reaches the chosen chat, and Start turns on full automation. A greeting gets its reply with the name and the numbered list; a listed number and a button's words both act as a tap. An image or a request for a person hands off silently: no reply, the chat unread with the Human Needed label. A staff message takes over; Return to bot removes the label. A lost login pauses only that Page. A reply not started by its deadline is cancelled; one started with no result goes to staff and is never resent. |

## 12. Delivery order and launch decisions

0. **Initial messages.** Draft the first three to five predefined messages from the sample chats in all three languages, with `{first_name}` and no-name versions, and agree on the button set. Run this alongside step 1.
1. **Meta feasibility.** Prove the webhook, reply, buttons, first-name lookup, contact labels, staff takeover and resume on a test Page. Verify actual ad referral behavior through a test campaign or permitted test event and document permissions.
   1a. **Telegram feasibility.** On a test Telegram account (a spare number) with a test bot, without Premium: connect the bot, receive a customer message with the first name, reply as the account, see whether staff messages and the bot's own messages reach the bot and how to tell them apart, whether button taps arrive, whether marking as read shows in the app, which voice formats play, and what the owner's per-chat pause does. Telegram work waits for this step, and anything that differs from §3.2 comes back to the owner.
2. **Local stack, rules, and dashboard.** Build the Docker Compose stack, PostgreSQL schema, Celery queues and sweeper, predefined message management, buttons, name rendering, silent handoff, review queue, and the full budget pause using simulated model charges. Demonstrate a real text reply with a name, a button flow, a media handoff, and recovery from a worker and Redis restart.
3. **Rules-only pilot.** Go live on each Page with buttons and exact rules only, with no model calls. A Telegram Page may start this step before the Facebook Pages (TG-08). Review every reply. Use unmatched free text to decide which cases the model must handle and to build the evaluation set.
4. **Model and spend verification.** Exercise real Jev requests with redacted test data. Verify usage fields, cost reconciliation, the dedicated key budget, concurrent admission, and failure behavior. Run held-out evaluations.
5. **Shadow mode.** Record the model's would-send and would-handoff decisions on live free text with a separate capped test key. Keep shadow decisions isolated from live ownership, label, and outbound job state. Staff review the decisions.
6. **Model pilot.** Enable model selection for the chosen messages. Check the handoff queue, review results, automation errors, and spend daily. Expand only after staff have reviewed actual errors and coverage.

### Owner decisions required before live launch

- Confirm the Pages, staff owners, coverage hours, and how staff monitor the queue and respond during outages.
- For Telegram: the phone number and account the business uses (a number kept for support only is best), who owns the customer bot in Telegram's BotFather, which chats the bot manages, and which staff sign in to the account. The account owner accepts Telegram's Business terms.
- Assign reviewers. At the sample's volume of about 200 new conversations a day, expect several hundred automated replies to review daily. Decide when to switch to sample review.
- Approve the first predefined messages, translations, buttons, and link allowlist, and name the administrators who manage them.
- Set the live USD cap for each Page, the evaluation cap, and administrator responsible for monitoring and resuming the system. Confirm the proposed monthly period and explicit resume behavior.
- Define “App Downloaded” and “Converted” in terms of evidence staff can verify. If trusted app events are unavailable, use a documented staff confirmation process.
- Approve transcript, name, and backup retention, provider terms, the supported Graph API version and permissions, and the final model quality thresholds.

**V1 is complete** when a new eligible customer message on any connected Page receives the correct predefined message in the right language, with the first name where the message uses it; an unsupported or unsafe message reaches the labeled human queue silently; every automated reply appears in the review queue; admins can add, edit, enable, and disable messages from the dashboard; the budget pause blocks every automated reply on a Page at its threshold; admins can connect another Page from the dashboard; a customer writing to a connected Telegram account gets the same behaviour, with handed-off chats left unread for staff; the local stack survives worker and Redis restarts without lost or duplicate sends; and operators can verify those outcomes from the dashboard and acceptance tests.

## 13. Changes

### 2.12

- Messenger by browser, temporary until Meta verification (§3.3, WEB-01 to WEB-08, test T24; user, 2026-12-20): a script drives Business Suite in Chrome with a staff account; a start check after every login; random delays; buttons as a numbered list; handoff by unread and the Human Needed label. The system also talks to facebook.com through that browser for this period only.

### 2.11

- Telegram Business (§3.2, TG-01 to TG-08): customers write to the business's Telegram phone number, and a second, customer bot replies on behalf of that account through Telegram Business; no Premium needed. Each connected account is approved by an admin and works like a Page with its own messages, languages, and budget; Telegram may go live before Facebook (user, 2026-12-19). Handoff stays silent: chats the bot answered are marked read, so handed-off chats stay unread for staff in the Telegram app. Buttons depend on the first Telegram test (new step 1a). Changes to §1, the decisions table, §2, HND-02, LBL-01, §7, DEP-01, DATA-01, §9, §12, and new test T23. The Telegram Bot API now also carries customer conversations, through the separate customer bot.

### 2.10

- Default language per Page (LANG-06): an optional Page language used when a new customer's language is not clear yet (for example a first "hi"), for that turn only, instead of going to staff. Without one, nothing changes (user, 2026-12-15, after a first "hi" on the Foundry Academy test Page went to staff).

### 2.9

- Hosting option: the same stack can run on an Oracle Cloud Always Free A1 (ARM, 12 GB) server, so the bot can stay online while Meta reviews the app and before a host computer exists (user, 2026-12-15). There is no office network, so staff open the dashboard through the Cloudflare tunnel behind Cloudflare Access (an email login); the server opens no port. The local machine stays the default. Changes to §1 and the decisions table. Design §30.

### 2.8

- Language detector per Page (LANG-05): word lists (default), AI when unsure, or AI for every message. A small pinned model chooses among the Page's languages; failures fall back to the word lists; the cost counts toward the Page. The model is chosen by testing Jev (language question only) and Gemini 2.5 Flash-Lite on the practice questions against labels the word lists did not make (user, 2026-11-22). Changes to the decisions table, new LANG-05, EVAL-02, DATA-01, and new test T22.

### 2.7

- Translate first (RPL-05): an option admins switch on per Page and language, off by default, after an evaluation run with translation. The customer turns are translated to English by a pinned low-cost model (Gemini Flash-Lite, user, 2026-11-21) through the same Gateway key before the selection model chooses; rules, buttons, the reply language, and the reply itself are unchanged. Failures fall back to the original text. The translation counts toward the Page's budget and is shown to staff. Changes to §1, the decisions table, PAGE-02, RPL-03, REV-01, §7, DATA-01, EVAL-02, and new test T21. Translation is no longer excluded.

### 2.6

- Predefined messages can carry files (MSG-CAT-04, MSG-08): up to three pictures, videos, or voice recordings per language, uploaded by admins, with the text before or after them, and files-only variants. Each bubble is sent in order; a failed or unknown bubble stops the rest and hands off. Files are stored in the database and backups; the CSV shows file names only. Changes to MSG-CAT-01, MSG-CAT-02, REV-01, §7, DATA-01, §9, and new test T20 (user, 2026-11-21).
- Understanding customer images, voice notes, and videos stays out of V1 and is recorded as a later option in `futurework.md`.

### 2.5

- One installation serves several Facebook Pages (§3.1, PAGE-01 to PAGE-04). Admins connect a Page in the dashboard with its token, which is stored encrypted. Each Page has its own messages, buttons, triggers, languages, labels, menu, budget cap, and pause. Staff, queues, review, alerts, the link allowlist, and sensitive terms are shared. Multi-Page support is no longer excluded.
- Budgets are per Page (BUD-08). One shared live Gateway key with a key budget of at least the sum of the caps. Drift or a Gateway rejection pauses all Pages.
- Admins can add languages (LANG-04). A new language runs on buttons and rules until its evaluation passes and the model is switched on for it, per Page.
- New tests T18 and T19. Translating customer text before choosing a message is recorded as a later option in `futurework.md`.

### 2.4

- Admins can export all messages to a CSV file and import a CSV file (MSG-CAT-02). An import is checked first and saves nothing until the admin confirms, is all-or-nothing, uses the editor's checks, never enables, disables, or archives a message, and is recorded in the audit log.

### 2.3

- How-to answers about money (how to deposit, where the bank details are, how to upload the receipt, how to withdraw, the minimum amount, promo codes, the first-deposit bonus) may be automated messages. Only payment *problems* (money not received, a receipt that will not upload, a failed withdrawal), refunds, disputes, and complaints go to staff (§4.1, MSG-CAT-03). The first messages follow the client's templates.

### 2.2

- Names may contain the zero-width joiners that Sinhala script uses inside letters, and must contain at least one letter (NAME-02).

### 2.1

- Added Telegram as an allowed outbound service for operator alerts, alongside dashboard alerts (DEP-02).
- Hosting is a Windows or macOS machine with Docker Desktop. Development is on macOS.
- The Cloudflare Tunnel connector runs as an isolated container (DEP-01).
- Added handoff reasons `SEND_FAILED` and `STAFF_TAKEOVER` (HND-01).
- Linked the technical design.

### 2.0

- Removed all product-specific compliance content. The general rule that payment, withdrawal, dispute, complaint, and age questions go to staff stays (narrowed to payment problems in 2.3).
- Handoff is now silent. Removed the handoff acknowledgement.
- Added review of every automated reply, with one-action handoff from review and an optional sample mode (REV-01, REV-02).
- Added the `{first_name}` placeholder with no-name versions, based on how the Page addresses customers today (§4.4, MSG-07).
- Replaced the approval workflow with admin-managed predefined messages: add, edit, enable, and disable in the dashboard, live at once, with automatic versions (§4.3).
- Moved the runtime to Celery, Redis, and PostgreSQL in local Docker Compose, with PostgreSQL as the source of truth for jobs, separate queues, a sweeper, and per-conversation locks (DEP-01, QUE-01, QUE-02). Only the Meta and AI APIs are external.
- Restored concurrent-safe budget admission for multiple workers (BUD-03).
- Added a review queue screen and replaced the saved-replies screen with a predefined messages screen (§7).
- Updated tests for silent handoff, names, message management, review, and queue resilience (T05, T14–T17), and removed the responsible-gambling test.
