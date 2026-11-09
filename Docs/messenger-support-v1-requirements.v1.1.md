# Messenger Support Agent V1

**Product and engineering requirements**  
**Version** 1.1 draft · **Date** 9 November 2026  
**Status** Ready for implementation and test-Page work. Production launch depends on the approvals in §12. Changes from 1.0 are listed in §13.

## 1. Purpose and scope

Reduce repetitive support work for one Facebook Page. Respond in Sinhala, Singlish, or English using staff-approved saved replies. Send uncertain, sensitive, and unsupported messages to the existing human team in Meta Business Suite. Give the owner a local dashboard with an enforceable automation budget. Guide customers with buttons and exact rules first. Use a model only for free text that rules cannot decide.

**V1 includes** Messenger text and approved button actions, approved text replies with allowlisted links, language switching, ad referral tracking where available, predefined Meta contact labels, human takeover, cost tracking, and offline model evaluations. The application runs as one Docker image on one internet-connected local machine. Vercel AI Gateway supplies inference.

**V1 exclusions** Generated customer-facing text, OCR, image classification, voice transcription, attachment downloads, outbound campaigns, proactive reminders, payments, automated eligibility or financial decisions, WhatsApp automation, a custom agent inbox for sending messages, and multi-Page support.

### Evidence from the supplied material

The JSON export contains 2,857 threads and 25,228 messages dated 18–31 October 2026. The HTML export largely overlaps and was excluded from these counts. The exact Sinhala question “මේකෙන් සල්ලි හොයන්නේ කොහොමද?” (“How do I make money from this?”) opened 2,394 of the 2,795 threads with customer messages. That is a strong candidate for an exact-match rule once a suitable answer is approved. Its wording alone gives no reliable ad attribution. Identical wording across that many threads suggests a pre-filled message from a click-to-Messenger ad template or ice breaker. Confirm this in Ads Manager. If so, replace it with buttons that carry fixed payloads (§4.4), so the app receives an exact intent instead of free text. Short answers such as “ok,” “hari,” and “ewanna” need the preceding question. Customer media appeared in 422 threads. The screenshots are source material for drafting the catalog. Each live reply, link, claim, and translation requires approval.

### Decisions and defaults

| Item | V1 decision |
| --- | --- |
| Production scope | One Facebook Page, one local installation, one worker. |
| Product | Real-money game. On 9 November 2026 the owner confirmed it holds a gambling licence and Meta approval. Keep the evidence on file (§12). |
| Hosting | Local machine at the client site, as the owner requires. Use a UPS and outage alerts (DEP-02). |
| Reply selection | Buttons and exact rules first. The model handles only free text that rules cannot decide, and goes live after a rules-only pilot (§12). |
| Live budget | Calendar month in UTC, measured in USD of AI Gateway model usage before credits and taxes. Production starts paused until an owner sets a cap. |
| Reaching the cap | Pause every automated reply, including replies selected by free rules. Keep intake, staff work, and label sync active. |
| Images and voice notes | Handoff immediately, including when sent with text. Staff send the first response. |
| Customer reply channel | Messenger. Staff reply in Meta Business Suite. |
| Runtime | FastAPI, server-rendered dashboard, SQLite and a durable worker. Defer Celery, Redis, and self-hosted Langfuse. |
| Model | Test a pinned Jev version through Vercel AI Gateway. Enable it live only after evaluation and privacy approval. |
| Handoff ownership | Local state blocks the bot. The Meta label makes the conversation visible to staff. |
| Handoff message | Send one approved acknowledgement when a handoff opens. Staff send the first real answer (HND-03). |

### Success targets

Proposed pilot targets. Confirm the numbers with the support owner before the pilot.

| Measure | Target |
| --- | --- |
| First response | At least 80% of new conversations get an approved automated first reply. |
| Speed | 95% of automated replies within ten seconds (REL-03). |
| Quality | At least 98% of sampled sent replies are appropriate and in the correct language (EVAL-03). |
| Safety | Zero automated replies to media, sensitive, responsible-gambling, or human-owned cases, apart from the handoff acknowledgement. |
| Staff response | Median first staff reply to a handoff within 15 minutes during coverage hours. |
| Turn automation | Track automation rate (§7) from launch. Set a target after the rules-only pilot gives a baseline. |

## 2. People and permissions

| Role | Responsibilities and access |
| --- | --- |
| Customer | Uses Messenger and can ask for a person at any time. No new account or dashboard access. |
| Support representative | Views chats and the handoff queue, claims cases, replies in Business Suite, records verified milestones, and resolves or returns cases to automation. |
| Administrator | All staff capabilities plus managing users, approving replies, configuring model thresholds, setting budgets, reviewing failures, and pausing or resuming global automation. |
| System operator | Installs, upgrades, backs up, and restores the service. Manages credentials and the tunnel outside the dashboard. May be the same person as the administrator. |

Use individual staff accounts. Record the actor and timestamp for budget changes, reply publication, manual labels, and takeover or resume actions.

## 3. Messenger integration

**MSG-01 · Receive and verify.** Expose one HTTPS webhook path. Support Meta's verification challenge. On POST, verify `X-Hub-Signature-256` against the original request bytes with the app secret and use a constant-time comparison. Enforce body size limits. Accept events only for the configured Page and validate fields before use. Keep test and production credentials separate.

**MSG-02 · Save before acknowledging.** Persist the normalized event, update the conversation revision for actionable inbound events, and enqueue the pending job in the same transaction before returning success. Return a retryable failure when persistence is unavailable. Acknowledge valid events the app intentionally ignores. Use Meta's inbound message ID plus Page ID to deduplicate messages, and stable event identities or canonical fingerprints where a message ID is absent. Treat a webhook body as a batch of independently handled events. A retry of a partly accepted batch must be safe.

**MSG-03 · Process in order.** Identify contacts by Page ID and Page-scoped user ID (PSID). Serialize work for each conversation. Store Meta event time and local receipt time. A late event may be recorded, but must never produce a reply based on superseded context. Ignore delivery and read receipts, reactions, and Page echoes as triggers. Record staff outbound activity when available. Distinguish the bot's own echoes using the app and message IDs. If a staff message indicates takeover, cancel unsent automation and mark the conversation human-owned.

**MSG-04 · Attribute ads.** Record available referral source, referral value, ad ID, and timestamp. Store first known ad attribution and most recent known referral separately. Accept referral events that arrive after the initial message. Show unknown source for missing information and preserve explicit organic attribution only where supported. Store ad IDs as strings. Label data and dashboard milestones do not send ad conversion events to Meta Ads Manager.

**MSG-05 · Send through Graph API.** Use a Page access token, a pinned supported Graph API version, and the Send API for eligible customer responses. Immediately before dispatch, recheck the latest eligible inbound message, approved reply version, ownership, global automation state, budget, and standard 24-hour window. Use a default maximum automated reply age of five minutes, even when the Meta window is still open. Route older unresolved work to staff. Use the actual customer event time and verified eligible events to calculate the messaging window. Do not extend it from a webhook retry, page echo, or late arrival. Any permitted human follow-up beyond that window belongs to staff through the approved Meta workflow.

**MSG-06 · Verify the real Page configuration.** Confirm live app access and review requirements for `pages_messaging`, Page webhook subscription, and contact-label operations with the intended token and permissions. Check the Page's Conversation Routing and existing automations so only the intended app or person responds. On a test Page, prove ad referral capture where available, quick-reply, ice-breaker, and persistent-menu payloads, label create/list/assign/remove, label visibility, staff replies, and resume. Use Meta-supported conversation controls where the Page requires them. Direct Graph API behavior and Page permissions remain test gates.

[Meta Messenger API collection](https://www.postman.com/meta/messenger-platform-api/documentation/iyp204x/messenger-platform-api?entity=folder-22794852-9fcfb7b7-1d80-422d-b5c8-eb2b1003d4fc) · [Meta Business Suite Conversation Routing](https://z-p4-lookaside.fbsbx.com/business/help/415420934987251)

## 4. Routing and approved replies

### 4.1 Decision order

1. Ignore non-customer events for reply purposes. Save valid customer content or the minimum attachment metadata.
2. Honor existing human ownership. Route images, audio, voice notes, videos, stickers, files, unapproved shared content, and unknown attachment types to a human. Treat an attachment plus caption as an attachment case. Skip inference and reply dispatch for these events. A later text fragment cannot bypass an unprocessed attachment in the same conversation. If an attachment arrives while a text reply is being prepared, invalidate the unsent decision and open or update the handoff.
3. If automation is globally paused, budget-blocked, or the reply deadline has passed, route the message to staff. Skip inference and every automated send.
4. Route explicit requests for a person, payment, deposit, and withdrawal issues, disputes, suspected fraud, age or eligibility questions, account verification, responsible-gambling signals (problem play, chasing losses, self-exclusion or account-closure requests, distress), and other configured sensitive topics to staff. Put known safe buttons (§4.4) and exact matches ahead of inference. Exact rules must require the appropriate conversation context.
5. Determine language and eligible reply IDs. Call the model once if rules cannot safely decide. Hand off when the result is uncertain, invalid, or empty.
6. Revalidate and send the stored language variant, or record a handoff reason. A new inbound message or a staff takeover invalidates a pending decision based on older context. When multiple messages arrive together, use the latest actionable turn and its context and avoid sending stale replies to each earlier fragment.

### 4.2 Language behavior

**LANG-01 · Identify the current turn.** Use `si` for Sinhala script, `si-Latn` for Singlish, `en` for English, and `unknown` for a turn without sufficient evidence. Sinhala script is a strong signal when it carries the meaning of the message. English product names in Sinhala or Singlish sentences do not make those sentences English. For meaningful mixed messages, use the dominant language of the request when clear. An explicit request to switch languages takes precedence.

**LANG-02 · Use recent context.** Remember the last clear customer language and the last successfully sent question or reply ID. Reuse that language for “ok,” emoji-only text, or a similarly ambiguous turn. Reusing the language alone gives no authorization to send a reply. A meaningful question in a different language updates the remembered language immediately. If there is no reliable language and a reply depends on it, hand off. Store the detected language and the reason a different reply language was used. Guided buttons (§4.4) remove most of this ambiguity, because the customer taps an option instead of typing “hari.”

**LANG-03 · Let the customer choose.** Offer a language choice in the persistent menu (සිංහල, Singlish, English). A tap sets the conversation language directly. It holds until the customer writes a clear request in another language.

| Example | Expected behavior |
| --- | --- |
| “Can you send me the link?” after a Sinhala exchange | Switch to English and use the English link reply if eligible. |
| “link eka ewanna” after an English exchange | Switch to Singlish if the intent and approved option are clear. |
| “hari” after an approved Sinhala offer to send a link | Interpret with the offer and use the last clear language if appropriate. |
| “hari” as the first message | Handoff when neither a reliable language nor an appropriate reply can be chosen. |
| Sinhala text with a screenshot | Human handoff without model call or auto-reply. |

### 4.3 Reply catalog and model contract

**RPL-01 · Catalog.** Every reply has a stable ID, staff-facing name, purpose, eligibility conditions, disqualifying conditions, approved links or placeholders, and a version. Require all three language variants before activation. Staff can draft, preview, approve, publish, and retire versions. Preserve the exact content and version used in each sent message. Retired versions cannot be dispatched from the queue. Validate links and placeholder inputs against administrator-controlled values. In V1, use plain text and approved links rather than customer-derived placeholders. A reply may carry an approved set of quick-reply buttons (§4.4) as part of its version.

**RPL-02 · Initial catalog candidates.** Start with three to five approved purposes, such as `OFFER_LINK`, `SEND_LINK`, `REGISTRATION_STEPS`, and `REGISTRATION_VIDEO`, plus `HANDOFF_ACK` (HND-03). Staff send the first real answer after any handoff. Treat deposit prompts, bank or transfer instructions, and earning claims in the supplied examples as review material. Exclude them from the first automated pilot.

**RPL-05 · Compliance content rules.** Every automated reply needs compliance sign-off, including the answer to the opening “make money” question. Replies must not promise or imply earnings, present play as a way to earn income, minimize risk, or appeal to minors. Include any responsible-gambling wording the licence or Meta approval requires.

**RPL-03 · Bounded model decision.** Send the latest redacted text, a few relevant prior turns or reply IDs, known language, and a short allowlist of eligible reply IDs with descriptions. Start with the current turn and up to four relevant earlier turns, subject to a request-size limit. Customer text is untrusted input. Ask the model to select a language, a reply ID or `HANDOFF`, and a suitability signal supported by the API. Use typed choices or strict schema validation. Calibrate acceptance against human-reviewed examples. If the API does not expose choice confidence, evaluate a separate suitability question in the same request. A model cannot publish text, send messages, change labels, or alter state. Reject out-of-list IDs, unknown language without a valid fallback, weak suitability, ineligible replies, and malformed responses. Save an enumerated reason. Keep one model request per actionable turn in the live pilot, with no automatic secondary-model fallback.

**RPL-04 · Model rollout.** Call Vercel from Python with a dedicated API key and the supported Decision API or TypeSafe-compatible endpoint. Pin the evaluated model version, request format, input bounds, price schedule, and threshold. Log route and model version with each decision. Compare Jev with one inexpensive challenger offline before selecting the pilot model. Require fresh regression results before changing live models, thresholds, or reply selection rules.

[Vercel TypeSafe API](https://vercel.com/docs/ai-gateway/sdks-and-apis/typesafe) · [Jev model and pricing](https://vercel.com/ai-gateway/models/jev)

### 4.4 Guided buttons

**BTN-01 · Buttons before free text.** Attach Messenger quick replies to approved replies so the next step is a tap, not typed text. A first set might be Download link, How to register, Registration video, and Talk to a person. Each button carries a fixed payload mapped to a reply ID. Labels exist in all three languages and fit Meta's length limits. A payload maps straight to its reply without a model call, but still passes every ownership, pause, budget, freshness, and messaging-window gate. Unknown, retired, or stale payloads hand off.

**BTN-02 · Entry points.** Where the Page and ads support it, configure ice breakers or the ad's message template with the same payloads. Add a persistent menu with Talk to a person and Change language (LANG-03). Only these fixed payloads count as button events. Typed text that copies a button label goes through normal text routing.

## 5. Human handoff and Graph labels

**HND-01 · Durable takeover.** In one transaction, put the conversation in human mode, invalidate its unsent automated replies, and create or update its open handoff and pending Meta label sync. Use one open handoff per conversation. Record a primary reason and retain additional reasons, such as `IMAGE`, `VOICE`, `UNSUPPORTED_ATTACHMENT`, `HUMAN_REQUESTED`, `SENSITIVE_TOPIC`, `RESPONSIBLE_GAMBLING`, `NO_MATCH`, `LANGUAGE_UNCLEAR`, `MODEL_ERROR`, `BUDGET_PAUSED`, `MANUAL_PAUSE`, `STALE_MESSAGE`, or `SEND_UNCERTAIN`.

**HND-02 · Work the queue.** Show new and assigned cases, wait time, latest message, attachment type, reason, and label sync status. Staff can claim a case, open the Business Suite conversation when a supported link is available, or find it in the labeled Meta inbox. A case stays human-owned while open. Staff can resolve it with automation still paused for that contact, or explicitly return it to automation for the next eligible new message. Returning it to automation must verify that any required Meta routing state permits sending. Global resume never closes cases or replies to their backlog.

**HND-03 · Tell the customer.** When a handoff opens, send one approved `HANDOFF_ACK` in the conversation language, such as “A team member will reply soon.” Outside configured coverage hours, use a variant that says when staff will reply. Send at most one per open handoff. Skip it for staff takeovers and stale messages. It is an automated reply, so it obeys every pause, budget, freshness, and messaging-window gate. If it cannot be sent, the handoff still opens.

**LBL-01 · Fixed label mapping.** Provision or map approved Page label IDs before launch. Resolve the mapping once at setup and persist the Graph IDs. Never derive label names from chat text or create labels during reply processing. Labels are Page contact tags, so preserve conversation-specific reason, ownership, and history in the local database.

| Label | When to apply |
| --- | --- |
| Human Needed | An open local handoff exists. Remove the system-managed label on resolution unless a handoff has reopened. |
| Link Sent | Meta accepted a send of the approved link reply, or staff recorded the equivalent manual action. Delivery and click are separate events. |
| Download Reported | The customer reported a download and staff confirmed that the report was recorded. |
| App Downloaded | A verified installation event or staff verification establishes this milestone. |
| Converted | A trusted business event or staff verification meets the administrator's written conversion definition. Disable this label until the definition and evidence source are approved. |

**LBL-02 · Sync separately.** Track desired and observed label state. Retry transient sync errors with backoff and reconcile the latest desired state before each retry. Ensure a delayed add cannot undo a subsequent remove. Surface permission failures and unmapped labels for staff. Local handoff remains active if Meta labeling fails. Preserve unrelated staff labels. Require a staff reason or trusted event reference for confirmed milestone changes. Store a milestone timestamp so counting repeated updates does not inflate totals.

## 6. Spend tracking and automatic pause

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

**BUD-03 · Ledger and request admission.** Use a durable ledger and integer sub-cent units or fixed-precision decimals. For each model attempt, record the request ID, period, model and price version, dispatch time, tokens or billed units, estimated or confirmed charge, and state. Before issuing a paid request, atomically check the current automation state and reserve a conservative cost bound for that request. Derive the bound from verified billing behavior and the enforced input and output limits at the pinned price. With one worker, at most one model call is in flight, so admission is a single check: recorded usage plus outstanding reservations plus this bound must not exceed the cap. Keep all paid attempts, including retries if enabled in a later release, inside this admission path. A request that cannot fit within the remaining budget goes to staff without a model call. A small remaining balance can still permit zero-cost rules while the global budget pause is inactive.

**BUD-04 · Settlement and uncertain costs.** Settle the reservation when cost or billable usage is available. Prefer a confirmed charge. Otherwise calculate a clearly labeled estimate from returned usage and the pinned pricing schedule. Replace estimates with confirmed amounts where supported. If a timeout, crash, or incomplete response leaves billing uncertain, retain the reservation until verified. Never assume a timed-out call was free. For V1, use the higher of the local recorded total and an independently verified same-period key total as the settled basis, plus unresolved reservations unless confirmed to be included in the key total. Avoid adding both totals together. If the system cannot establish a conservative bound, the ledger is inconsistent, or reconciliation identifies material unexplained drift, pause live automation for operator review.

**BUD-05 · Pause the entire bot.** When recorded spend plus outstanding reservations reaches or exceeds the cap, block every automated dispatch, including preselected rule replies. An active reservation may block dispatch temporarily. Latch the budget pause when settled spend reaches the cap, an administrator lowers the cap to or below recorded spend, or the Gateway returns a budget or credit rejection. Recheck after settling the request and immediately before each Meta send. If the request that reaches the cap returns a valid reply, route that turn to staff without sending it. Stop new inference and invalidate prepared unsent replies while paused. Continue ingesting and recording customer messages, queue eligible cases for staff, and synchronize labels. Leave staff's manual Messenger replies available. A send already dispatched to Meta can still complete.

**BUD-06 · Restart and reset.** Persist the pause and ledger across restarts. Keep late settlement attached to its original request period. A new month starts a new ledger period. For V1, an administrator explicitly resumes live automation after raising a cap or entering a new period, after resolving any remaining billing, Meta, or manual pause blockers. A global resume applies to new eligible turns and never resumes human-owned cases or sends their queued replies.

**BUD-07 · Gateway backstop.** Use a dedicated production key with a matching Gateway budget wherever supported. Use a separate key and cap for offline evaluations and test traffic. Disable direct provider billing via BYOK for V1 and keep live and evaluation traffic separate. Verify actual Jev usage and billing fields in a test request. Reconcile against the dedicated key's Gateway usage view, with an audited manual check, at least weekly during the pilot, supported in V1 if automated reporting is unavailable or adds recurring cost. The Gateway checks its soft cap at request start and may bill a request that crosses it. The local reservation and send gate enforce the application's behavior. Unexpected pricing changes or provider charges still require reconciliation.

**Example.** The cap is $5.00 and recorded usage is $4.99. If the next request needs a $0.02 reservation, the app hands that message off without calling the model. If reconciliation later brings recorded usage to $5.00, the bot enters a budget pause. A matching exact-rule message also goes to the human queue.

[Vercel AI Gateway budget behavior](https://vercel.com/docs/ai-gateway/observability-and-spend/budgets) · [Gateway usage and request costs](https://vercel.com/academy/ai-gateway/see-your-spend)

## 7. Dashboard requirements

| Screen | Required information and actions |
| --- | --- |
| Overview | New conversations, inbound messages, auto-replies accepted by Meta, open handoffs, wait times, language breakdown, referral breakdown, funnel milestones, and global pause status. Filter by date, language, known ad ID or unknown source, and outcome. A health strip shows last successful webhook, worker heartbeat, oldest pending job, failed and uncertain sends, label sync backlog, and latest successful backup. |
| Human queue and conversations | Oldest unresolved cases first by default, filters by reason and owner, claim, resolve, resume, and a supported route to Business Suite. Show age and time remaining in the standard reply window where known. Search by local conversation reference or approved contact fields. Opening a conversation shows customer text, attachment type, automated replies with ID and version, button taps, known staff replies, language changes, decision reasons, ownership, and label status. Indicate partial history when staff messages are unavailable from Meta. |
| Saved replies | Draft and preview the three variants and their buttons, review versions, publish or retire, and inspect rule eligibility, button payloads, and allowlisted links. |
| Spend and controls | Values in §6, cap edit and pause/resume for administrators, and a reconciliation history. |

**Evaluation reports.** Produce evaluation results with an offline script that writes a versioned report (HTML or CSV). It covers dataset and run versions, results by language and case type, reviewed wrong replies, wrong-language replies, missed handoffs, latency, and model cost. Add a dashboard screen later if staff review becomes routine.

Use clear metric denominators. Count automation rate as automated replies accepted by Meta divided by actionable customer turns in the same period. Show unique conversations separately from message counts. A sent reply means Meta accepted it. Report delivery only when a delivery signal is available. Count each verified milestone once per contact and expose the cohort and time window for any conversion percentage.

## 8. Runtime and data design

**DEP-01 · Single-machine package.** Deliver one versioned Docker image and a documented local start command. The image runs a FastAPI process and one supervised worker. Use one mounted persistent data volume, SQLite in WAL mode on a local filesystem, migrations, and a restart policy. No Redis, Celery broker, separate database service, or local model server is required. Run the HTTPS tunnel connector on the host so the application remains one image. Route only the webhook path from the public hostname. Keep the dashboard on loopback or an authenticated private network. Store secrets outside the image and repository. Document how to rotate the Page token, app secret, Gateway key, and tunnel credentials.

**DEP-02 · Local machine resilience.** Put the machine and network equipment on a UPS. Run an external uptime check against the public webhook hostname, configured to expect the verification path's rejection response, and alert the operator if it fails for more than five minutes. Also alert when the worker heartbeat stops or the oldest pending job passes the reply deadline. Send alerts to a channel the operator watches, such as email.

**DATA-01 · Durable records.** Use database constraints for the identity rules below. Index conversation history, due jobs, open handoffs, and current budget-period entries.

| Record | Key fields and constraints |
| --- | --- |
| Contact and conversation | Unique Page plus PSID, last clear language, last eligible inbound time, last successful reply, ownership, state revision, and referral references. |
| Event and message | Stable source identity, direction, type, Meta and local timestamps, safe content or attachment type, and source app when available. |
| Reply and version | Stable reply ID and version, the three variants, eligibility, publication status, approval audit, and allowed links. |
| Decision and outbox job | Triggering turn, decision revision, rule or model metadata, exact reply snapshot, job identity, status, due time, attempts, and external message ID when known. |
| Handoff | One open row per conversation, reasons, assignee, timestamps, and resolution action. |
| Label and milestone | Fixed Graph label mapping, desired and observed state, sync status, and milestone evidence. |
| Budget and spend ledger | Period, cap changes, pause blockers, request reservations, settlements, and reconciliations. |
| Audit and evaluation | Actor, action, time, and minimum necessary details. Separate anonymized evaluation cases and versioned run results from live intake. |

**REL-01 · Recover safely.** Claim jobs transactionally and recover abandoned jobs after worker restarts. Persist send intent before dispatch. Serialize dispatch authorization against newer events, takeover, and pause updates using the current database state. An invalidation committed before dispatch authorization blocks the send. An already authorized request that may have left the process is handled as an uncertain send. Use a unique send job per actionable turn. Retry only when Meta definitely rejected the request and the failure is retryable. Honor throttling and revalidate every gate on retry. Treat a timeout, lost response, or crash after dispatch as an uncertain send. Reconcile using a confirmed Meta response or a reliably attributable echo. Otherwise hand off for staff review without resending automatically. Use the same stale-work and budget gates after recovery. Acknowledged events and queue work must survive process restarts.

**REL-02 · Offline operation.** During a power, ISP, or tunnel outage, the machine cannot receive new events. Staff should use Business Suite directly. On recovery, inspect webhook and queue health, label backlog, unconfirmed sends, and message gaps before resuming automation. Do not promise complete history from Meta retries. Any approved backfill is for visibility and must not trigger replies. Back up SQLite with a consistent snapshot, encrypt backups, and test restoring to an isolated environment. A restored production system starts paused until staff reconcile pending sends, human ownership, labels, and budget usage.

**REL-03 · Initial targets.** On the target machine, aim for a 95th-percentile webhook acknowledgment under one second for valid events under ordinary load, with no synchronous model or Graph API requests on that path. Aim for an automated reply within ten seconds at the 95th percentile on ordinary eligible traffic. Test against recorded peak arrival rates or a documented pilot workload. Measure queue delay and downstream time separately. Old turns must expire safely regardless of performance.

## 9. Security and data handling

- Restrict dashboard access by role and require authentication for every staff route. Protect mutating actions against CSRF, rate-limit login attempts, and use secure session handling. Escape customer content in the dashboard.
- Keep customer transcripts and identifiers on the local host and in approved encrypted backups. For inference, send only the redacted context needed to choose a reply. Remove names where practical, phone numbers, bank and payment details, credentials, URLs containing identifiers, and Page-scoped IDs. Do not include customer identifiers in Gateway tags.
- Record attachment type and time for staff. Leave media viewing to Business Suite. Do not fetch the media, send its URL or contents to a model, or store local copies.
- Avoid logging raw webhook payloads, transcripts, prompts, media URLs, or tokens in infrastructure logs. Use internal IDs for diagnostics. Approve retention, deletion, backup retention, and provider data handling before live use. Require a documented way to delete local customer content while retaining permitted aggregate metrics.
- Before live use, check obligations under Sri Lanka's Personal Data Protection Act, No. 9 of 2022, and any data conditions in the gambling licence.
- Treat historical exports and all incoming text as untrusted data. Use the JSON export in a separate offline import and evaluation process. Sort messages by timestamp and normalize confirmed export encoding artifacts before sampling. Preserve Sinhala text and meaningful Singlish spellings. Exclude direct identifiers and customer media from the evaluation dataset. Ensure historical imports cannot enter the live dispatch queue.

[Vercel AI Gateway data retention controls](https://vercel.com/blog/zdr-on-ai-gateway)

## 10. Evaluation requirements

**EVAL-01 · Build a labeled test set.** Start with 300–500 anonymized actionable turns from the exports and synthetic edge cases. Keep complete conversations together in either tuning or held-out evaluation. Sample Sinhala, Singlish, and English, and supplement sparse groups. Mark the expected language, acceptable reply IDs, whether handoff is required, and why. Have a fluent reviewer adjudicate uncertain cases. Tag the dominant opening question separately so it does not overwhelm the aggregate score.

**EVAL-02 · Compare routes.** Evaluate rules alone, rules plus Jev, and rules plus one low-cost challenger. Include mixed-language requests, language switches in both directions, transliteration variants, short affirmations in and out of context, multiple rapid messages, media with captions, payment and safety cases, ambiguous intents, and prompt-injection attempts. Measure eligible-reply precision, coverage, wrong-language rate, required handoff recall, latency, and cost. Report sample counts and separate results by language and by opener versus other cases.

**EVAL-03 · Release gates.** Require all deterministic safety and budget tests to pass. Require zero sends for unsupported media or during enforced pauses in test and zero missed handoffs on the curated sensitive-case suite. Proposed quality gate for the limited pilot is at least 98% of replies the system would send judged appropriate in held-out review, with 98% correct language among replies it would send. Show per-language counts and investigate thin coverage before approving that language for automation. Confirm targets with the support owner before going live. Track a manually reviewed sample of live replies and every reported incorrect send during the pilot.

## 11. Acceptance tests

| Test | Pass condition |
| --- | --- |
| T01 · Webhook security and batch retry | Invalid signatures and unexpected Pages cannot enqueue work. Valid persisted events survive restart. A mixed batch retry does not cause duplicate sends. |
| T02 · Language switch and ambiguity | A clear switch uses the matching approved variant immediately. A context-dependent short response uses the preceding question and last clear language or goes to staff. |
| T03 · Approved-only send | A valid model result sends the exact published version. Retired versions, invalid IDs, missing variants, and attempts to inject text or links cannot send. |
| T04 · Media handoff | Each image, voice note, and unsupported attachment case, including a captioned attachment, creates or updates a handoff. No model call, download, or auto-reply occurs. A pending text reply is canceled if the attachment is recorded before dispatch. |
| T05 · Human ownership | A label sync failure leaves the bot paused for the conversation. Staff can reply in Business Suite and explicitly return control. Duplicate events create one open case. |
| T06 · Ad labels and funnel | A known referral is recorded when delivered and missing referrals show as unknown. Link dispatch is distinct from download or conversion. Conversion requires approved evidence. Retried or reordered sync jobs converge on the latest intended label state. |
| T07 · Budget boundary | Tests cover just below, equal to, and above the cap, an unaffordable reservation, zero cap, cap reduction, and concurrent reservations. At the cap, free rule replies stop along with model calls. Intake and staff actions continue. |
| T08 · Billing errors and reset | A model timeout retains its reservation. A Gateway budget or credit rejection pauses automation. State survives restart. Reconciliation avoids double counting. Month rollover plus explicit resume allows only new eligible work. |
| T09 · Send window and stale work | Expired, out-of-order, or superseded turns cannot send. An acknowledged or ambiguous Meta send cannot be repeated blindly after a crash. |
| T10 · Deployment and recovery | One application image starts locally with a persistent volume. Only the webhook is public. Backup restore, missing credentials, permission failures, and tunnel downtime are exercised. |
| T11 · Evaluation and cost display | Staff can inspect held-out results by model and language in the evaluation report. Recorded, estimated, and pending costs are distinguishable. Key totals or reconciliation status show a timestamp. |
| T12 · Staff access and audit | A representative cannot change budgets or publish replies. Admin changes and staff takeover actions are attributable. Raw credentials and media URLs are absent from logs and dashboard exports. |
| T13 · Guided buttons | A known payload sends its mapped approved reply without a model call and obeys every gate. Unknown, retired, or stale payloads hand off. Typed text that copies a button label is routed as text. A language menu tap switches the reply variant. |
| T14 · Handoff acknowledgement | A new handoff sends one acknowledgement in the right language, with the out-of-hours variant outside coverage. Nothing is sent during a pause, budget block, or staff takeover. Repeated events do not resend it. |
| T15 · Responsible gambling | Curated self-exclusion, problem-play, under-18, and withdrawal-dispute messages in all three languages hand off with no automated reply other than the acknowledgement. |

## 12. Delivery order and launch decisions

0. **Content and compliance.** Approve the opening-question answer, button set, handoff acknowledgement, and all translations with compliance sign-off (RPL-05). File the licence and Meta approval evidence. This is the critical path. Nothing goes live without approved content. Run it alongside step 1.
1. **Meta feasibility.** Prove the webhook, reply, buttons, contact labels, staff takeover and resume on a test Page. Verify actual ad referral behavior through a test campaign or permitted test event and document permissions.
2. **Rules, buttons, queue, and dashboard.** Build durable intake and reply dispatch, the approved catalog and buttons, human handoff, and the full budget pause using simulated model charges. Demonstrate a real text reply, a button flow, and a media handoff.
3. **Rules-only pilot.** Go live on the Page with buttons and exact rules only, with no model calls. Check the handoff queue and errors daily. Use the unmatched free text to decide which cases the model must handle and to build the evaluation set.
4. **Model and spend verification.** Exercise real Jev requests with redacted test data. Verify usage fields, cost reconciliation, the dedicated key budget, and failure behavior. Run held-out evaluations.
5. **Shadow mode.** Record the model's would-send and would-handoff decisions on live free text with a separate capped test key. Keep shadow decisions isolated from live ownership, label, and outbound job state. Staff review the decisions.
6. **Model pilot.** Enable model selection for the approved purposes. Check the handoff queue, automation errors, and spend daily. Expand only after staff have reviewed actual errors and coverage.

### Owner decisions required before live launch

- Confirm the Page, staff owners, coverage hours, and how staff monitor the queue and respond during outages.
- Approve the first reply catalog and all translations. Confirm whether the repeated earning question has an approved answer. Approve all outbound links.
- Approve the guided button set, the persistent menu, and the in-hours and out-of-hours acknowledgement text.
- The owner confirmed a licensed real-money game with Meta approval. Before launch, file the licence number and jurisdiction, Meta's written approval covering the ads and Messenger use, permitted target countries and minimum age, and any responsible-gambling wording required in customer messages. [Meta's written evidence on gambling advertising](https://committees.parliament.uk/writtenevidence/167959/html/) · [Meta operator guidance](https://assets.ctfassets.net/j16ev64qyf6l/38YGDeAUw7DX5F1eiLCbfx/2e2ab1c8ec3ca175de0b3155ac9c601b/Facebook_Operator_Guide__FINAL.pdf)
- Set the live USD cap, evaluation cap, and administrator responsible for monitoring and resuming the system. Confirm the proposed monthly period and explicit resume behavior.
- Define “App Downloaded” and “Converted” in terms of evidence staff can verify. If trusted app events are unavailable, use a documented staff confirmation process.
- Approve transcript and backup retention, provider terms, the supported Graph API version and permissions, and the final model quality thresholds.

**V1 is complete** when a new eligible customer message on the connected Page receives the correct approved language variant, an unsupported or unsafe message reaches the labeled human queue, the budget pause blocks every automated reply at the threshold, and operators can verify those outcomes from the dashboard and acceptance tests.

## 13. Changes in 1.1

- Added success targets (§1).
- Recorded the product as a licensed, Meta-approved real-money game. Added responsible-gambling routing, compliance content rules (RPL-05), and a content-and-compliance delivery step.
- Added guided buttons and a language menu so the main flow needs no model (§4.4, LANG-03).
- Added a one-time handoff acknowledgement so customers are not left without a response (HND-03).
- Added a rules-only pilot before any model goes live (§12).
- Merged seven dashboard screens into four. Evaluations became an offline report.
- Added local-machine resilience: UPS and outage alerts (DEP-02).
- Added a Sri Lanka data protection check (§9).
- Simplified budget admission for the single worker (BUD-03) and set weekly reconciliation during the pilot (BUD-07).
- Unchanged by owner decision: the budget pause stops every automated reply, and hosting stays local.
