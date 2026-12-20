# Messenger by Browser: Temporary Plan

**Version** 0.1 draft · **Date** 20 December 2026  
**Status** Plan for the user to approve. Nothing is built yet.  
**Lifetime** Temporary. It runs only until Meta business verification and App Review pass (B1.4). Then the Page moves to the normal Messenger path (S20) and this is removed (§12).

---

## 1. Why

The bot answers Facebook customers through Meta's official Messenger API. The real ETA Page cannot use it yet: Meta must first verify the business and approve the app (B1.4). That can take weeks.

Until then, a small program drives a normal Chrome window. It reads new chats in the Meta Business Suite inbox, gives them to the bot we already have, and types the bot's chosen replies. A plain script does the clicking. No AI controls the browser, so the AI still only picks a ready-made message and never writes text.

## 2. Decisions (user, 2026-12-20)

| # | Question | Answer |
| --- | --- | --- |
| 1 | How to drive the browser | A plain script (Playwright), not OpenClaw or Hermes. |
| 2 | Buttons | Business Suite cannot send tap buttons. A message's buttons are shown as a numbered list at the end of its text. The customer can type the number **or** the button's words, and the bot treats it like a tap. Other text goes through the rules and the model as usual. |
| 3 | Login | An **existing staff account** that already manages the Page. The risk is in §11. |
| 4 | Where it runs | A **visible Chrome window** on a normal computer (Mac or Windows), with a saved login. |
| 5 | Handoff signal | The chat is marked **unread** and gets the **Human Needed** label in Business Suite. |
| 6 | Lifetime | Only until Meta verification passes. |

Defaults assumed (say if any is wrong):

- One bridge serves one Page. The first Page is the test Page (for the checks), then the real ETA Page.
- Rules only at first, as in S20. The model is switched on later the same way as for any Page.
- Milestone labels are not set in Business Suite. Only **Human Needed** is added and removed. Milestones are still recorded in the bot.
- Voice recordings in a message go out as audio files, not as voice notes. Business Suite has no way to send a voice note from a file.

## 3. How it works

```mermaid
sequenceDiagram
  participant C as Customer (Messenger)
  participant BS as Business Suite inbox (Chrome)
  participant B as Bridge script
  participant W as webhook app
  participant K as workers
  C->>BS: message to the Page
  B->>BS: sees a changed chat in the list, opens it, reads new bubbles
  B->>W: POST /webhooks/fbweb/events (secret)
  W->>W: save event, create decide job
  K->>K: decide (buttons, rules, model) as today
  K->>W: send: add a command, wait for its result
  B->>W: take the next command
  B->>BS: open the chat, type the reply, press Enter
  B->>W: result (sent, failed, or unknown)
  Note over B,BS: handoff: no reply; the bridge marks the chat unread and adds Human Needed
```

The idea is the same as Telegram (design §32): reuse everything that is keyed by a Page. A browser Page is a row in `pages` with `channel = 'fbweb'`. Conversations, rules, messages, languages, budget, review, and the dashboard work as they are. Only three things are new:

1. **Reading** chats from the Business Suite screen (the bridge).
2. **Sending** by typing into the screen, through a command queue.
3. **The staff signal**: unread plus the Human Needed label, set by clicking.

### 3.1 Why a command queue

The bridge only makes outgoing connections to the bot. The bot never connects to the bridge. So the bridge can run on the same computer as the bot, or on a separate computer while the bot runs on the Oracle server (design §30). Only one browser window exists, so the bridge does one thing at a time: commands first, then a look at the inbox.

## 4. The bridge

A Python program (`python -m app.fbweb.bridge`) that runs on the computer with Chrome, outside Docker.

- **Chrome.** Playwright starts the installed Chrome (`channel="chrome"`) in a visible window, with its own profile folder `secrets/fbweb-profile/`. The login stays saved there. The folder is a secret: it is not in git, backups, or logs.
- **Login.** `python -m app.fbweb.bridge login` opens the window. A person logs in to the staff account, enters any code Facebook asks for, and opens the Page's inbox once. After that the bridge starts logged in.
- **Settings** (in `.env` of the bridge computer): `FBWEB_BOT_URL` (the webhook app address: `http://localhost:8001` on the same computer, or the tunnel address), `FBWEB_PAGE_ID` (the Facebook Page id), `FBWEB_SECRET` (from `secrets/fbweb_secret.txt`, 64 random characters, the same on both sides).
- **Loop.** Every second: run the next waiting command, if any. Every 3 seconds when there is no command: read the inbox list. Short random pauses (0.5 to 2 seconds) between clicks.
- **Heartbeat.** Every 30 seconds it reports to the bot: running, logged in, and the time of its last good inbox read.
- **Screen parts in one file.** Every place the script looks on the screen is in `app/fbweb/selectors.py`. When Facebook changes its screen, that is the one file to fix.
- **Local memory.** A small SQLite file (standard library) next to the profile keeps, for each chat: the last bubble it has read, and the texts it sent in the last 15 minutes. It survives a restart.

### 4.1 Finding new messages

The bridge does **not** trust the unread mark alone. The staff account is also used by a person, and opening a chat on a phone marks it read.

1. Open the Messenger tab of the Page's inbox (only Messenger, not Instagram or WhatsApp).
2. Read the top 20 rows of the chat list: name, last-message preview, time, and unread mark.
3. A row whose preview or time changed since the last look is opened. Rows that did not change are skipped. This stops the bridge from opening the same chat again and again.
4. In the open chat, read the bubbles after the last one it saw. Each bubble gives: incoming or outgoing, text, and attachment kinds.
5. Send them to the bot in one request, then remember the last bubble.
6. Leave the chat (go back to the list, or to an empty view, whichever the check in S30.1 shows works), so the next new message shows in the list.

### 4.2 What each bubble becomes

| Bubble | `kind` | Bot replies? |
| --- | --- | --- |
| Incoming, text only | `text` | yes |
| Incoming, with a photo, video, voice note, sticker, file, or anything else | `attachment` (kinds listed) | yes (to staff) |
| Outgoing, and the bridge sent this text in this chat in the last 15 minutes | `echo_bot` | no |
| Outgoing, any other (a staff member typed it, on any device or account) | `echo_staff` | no (staff takeover, §7.3) |

The staff account is shared with a person, so Business Suite shows the same sender name for the bot and that person. The bridge's own list of sent texts is what tells them apart. If a person types exactly the same text as the bot within 15 minutes, it counts as the bot's. That is rare and harmless.

### 4.3 Customer and time

- **Customer id.** The chat's id in the Business Suite address (`selected_item_id`) becomes the conversation's `psid`. S30.1 checks that it stays the same for one customer. It is not Meta's PSID, so these conversations do not carry over to the API Page later (§12).
- **First name.** The first word of the name in the chat header, through the existing name check (`usable_first_name`). It is set on every incoming message, like Telegram. No profile lookup.
- **Time.** The screen does not show exact times for every bubble, so `meta_ts` is the time the bridge read the bubble. The lateness and 24-hour rules use that time.
- **Event key.** `source_key` is `web:<chat id>:<sequence>`, where the bridge counts bubbles per chat in its local memory. A resend of the same request saves nothing twice.

## 5. Sending

`app/fbweb/client.py` has the same methods the send handler calls for Meta and Telegram: `send_message`, `send_attachment`, `upload_attachment`. The handler picks it when the Page's channel is `fbweb`. Authorization, gates, bubbles, results, and review (design §12, §27) stay the same.

### 5.1 The command queue

A new table `fbweb_commands`. One `send_message` call:

1. Adds a command (`send_text`, with the chat id and text) with a deadline 45 seconds ahead, and commits.
2. Checks every half second for its result.
3. **Done:** returns `ok`.
4. **Deadline passed and the bridge never took it:** cancels it in one update (`WHERE status = 'waiting'`). Nothing was typed, so this is `retryable`.
5. **The bridge took it but gave no result:** `uncertain`. It goes to staff and is never sent again (as Telegram, §32.6).

The bridge never starts a command after its deadline. So a late bridge cannot type a reply the bot already gave up on.

| Bridge result | Outcome |
| --- | --- |
| The new bubble appeared in the chat | `ok` |
| The chat could not be found, or Business Suite says it cannot reply (for example, after 24 hours) | `permanent` (`SEND_FAILED`) |
| Logged out, or a security check is showing | `auth`: `WEB_LOGIN` blocker for the Page, alert |
| A screen part was not found | `permission`: `WEB_BROKEN` blocker for the Page, alert |
| Typed and pressed Enter, but no bubble appeared in 15 seconds | `uncertain` |

### 5.2 Typing

- Text is put in with Playwright's `insert_text`, so Sinhala, emoji, links, and zero-width spaces go in exactly. New lines use Shift+Enter. Enter sends.
- **Files.** The bridge downloads the file from the bot (`GET /webhooks/fbweb/media/<id>`, with the secret), saves it to a temporary file, puts it in the file chooser, and sends. The temporary file is deleted. There is no saved copy at Facebook, so `upload_attachment` does nothing and there is no warm-up.
- **Speed limit.** At most 20 sends a minute (a setting). The bot waits rather than rushing.

### 5.3 Buttons as a numbered list

- When a message with buttons goes to a browser Page, the last text bubble ends with an empty line and the buttons as a list, in the reply's language:

  ```
  1. Download link
  2. How to register
  3. Talk to a person
  ```

  If the message ends with a file, the list is sent as one more text bubble at the end. The editor checks that the text plus the list fits Messenger's 2,000 characters.
- **Reading the answer.** Before the rules run, a turn on a browser Page is checked against the buttons of the last message the bot sent in this chat (`last_bot_message_id`, the version that was sent). The turn counts as a tap when, after the usual text clean-up (design §9.2), it is:
  - only the number (`1`, `2`, ...; also with a dot, like `1.`), or
  - exactly one button's words, in any of the Page's languages.

  It then goes on as the payload `BTN:<button id>`, with every gate, as a real tap does (BTN-01). Anything else is normal text.
- A number with no list before it, or a number that is too big, is normal text.

## 6. Staff signal and handoff

- When a handoff opens on a browser Page, the same transaction adds a command `mark_handoff` for the chat (not for `STAFF_TAKEOVER`, where staff are already in the chat). The bridge marks the chat **unread** and adds the **Human Needed** label. Nobody waits for it. It retries 3 times and then gives up quietly and logs it.
- **Return to bot** in the dashboard adds a command `label_remove` that takes the label off.
- A chat the bot answered is read, because the bridge opened it. So in Business Suite, staff look at **unread** chats and the **Human Needed** label.
- Staff reply in Business Suite as today. Their message is an `echo_staff` event, and the bot stays silent in that chat until **Return to bot**.

## 7. The bot side

### 7.1 Schema (migration 0014)

```sql
-- pages.channel also allows 'fbweb'. A browser Page has id 'fbweb:' || the Facebook Page id.
-- token_encrypted stays null.

CREATE TABLE fbweb_commands (
  id              bigserial PRIMARY KEY,
  page_id         text NOT NULL REFERENCES pages(id),
  conversation_id bigint REFERENCES conversations(id),
  kind            text NOT NULL CHECK (kind IN ('send_text','send_file','mark_handoff','label_remove')),
  payload         jsonb NOT NULL,     -- chat id, text or media id; no customer name
  status          text NOT NULL DEFAULT 'waiting'
                  CHECK (status IN ('waiting','running','done','failed','cancelled')),
  result          jsonb,              -- outcome and a short reason, never screen text
  deadline        timestamptz NOT NULL,
  attempts        int NOT NULL DEFAULT 0,
  claimed_at      timestamptz,
  finished_at     timestamptz,
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX fbweb_commands_waiting ON fbweb_commands (page_id, id) WHERE status = 'waiting';
```

- `automation_blockers` gets the kinds `WEB_LOGIN` and `WEB_BROKEN`, both Page-only, like `TG_AUTH`.
- Finished commands older than 7 days are deleted by the existing retention purge. The text in a command is customer-facing message text, which is already stored with the send.

### 7.2 Endpoints on the webhook app

All need the header `X-Fbweb-Secret`, compared with `hmac.compare_digest`. Missing or wrong: 401. With no `FBWEB_SECRET` set, they answer 404 and nothing runs.

| Endpoint | What it does |
| --- | --- |
| `POST /webhooks/fbweb/events` | A list of bubbles for one chat. Normalizes them (§4.2) and calls `ingest_batch`, with the same 200 and 503 rules as Meta. Only for a Page of channel `fbweb` that exists and is not removed. |
| `POST /webhooks/fbweb/commands/next` | Takes the oldest waiting command of the Page whose deadline has not passed (`FOR UPDATE SKIP LOCKED`), marks it `running`, returns it. Empty answer if none. |
| `POST /webhooks/fbweb/commands/<id>/result` | Saves the result. A login or screen problem opens the blocker (§5.1). |
| `GET /webhooks/fbweb/media/<id>` | The file of a message part, for a running `send_file` command only. |
| `POST /webhooks/fbweb/heartbeat` | Saves the bridge's state in `heartbeats` (`fbweb:<page>`). A `login_needed` or `broken` state opens the blocker. |

If the bridge runs on another computer, the tunnel also routes the path `webhooks/fbweb` (as B4.3 did for Telegram).

### 7.3 Alerts

- **Bridge stopped:** no heartbeat for 2 minutes. Alert *Facebook browser stopped*, with the Page name only.
- **Login needed** and **screen changed**: the blocker pauses the Page and alerts. An admin resolves it on Spend after fixing it. Spend checks that the last heartbeat is fresh and logged in before it resumes.
- While the bridge is down, nothing reaches the bot. Customers still reach the Page, and staff answer them in Business Suite as they do today.

### 7.4 Dashboard

- **Pages:** **Add a Facebook Page (browser)** with the Page id and name. It starts paused with `NO_CAP`, like any new Page. The channel column shows *Facebook (browser)*.
- **Browser Page screen:** shows the bridge state: last heartbeat, logged in or not, last inbox read, sends in the last hour, and the last error. It hides the token, menu, ice breakers, start message, profile push, and label setup.
- **Conversation:** says *Open this chat in Business Suite; it is unread and has the Human Needed label*.
- **Messages:** the editor checks the 2,000 characters with the numbered list.
- **Spend:** `WEB_LOGIN` and `WEB_BROKEN` explained in plain words.

### 7.5 What does not apply to a browser Page

Meta labels by API, milestone labels, the Messenger profile (menu, Get Started, ice breakers, start message), `MENU:*` and `GET_STARTED` payloads, ad referrals, profile lookups, real tap buttons, and voice notes from files. The opener question from the ad still arrives as text, so its exact rule works.

## 8. Privacy and security

- Customer text passes from the browser to the bot and is stored as today. It never goes to logs. The bridge logs only counts, chat ids, and error kinds, never names or text.
- The Chrome profile holds a live Facebook login. It stays on the bridge computer in `secrets/`, out of git and backups. Anyone with that folder can act as the staff account.
- The bridge does not use the Data folder or any export.
- The secret protects every endpoint. The bridge runs only on a computer the team controls.
- This changes a settled decision: the system now also talks to facebook.com through a browser, not only to the Graph API. That is accepted for this temporary period only (user, 2026-12-20).

## 9. Tests

Tests are mandatory, as for every module.

- **Fake inbox.** `tests/fakes/fbweb_inbox/`: a small local web page that looks like the parts of Business Suite the script reads (chat list, chat, text box, file chooser, unread, labels). Test code can add incoming messages, break a screen part, or show a login page. It records what was typed and clicked. It uses the same `selectors.py`.
- **Unit:** bubble to event (each kind, bot versus staff); event keys; number and button-words matching (each language, too-big numbers, no list before); the numbered list in the text and the 2,000 limit; command results to outcomes; secret check; the deadline rule; the bridge's local memory.
- **Integration (PostgreSQL):** the endpoints; a waiting command cancelled at the deadline is `retryable`; a taken command with no result is `uncertain` and goes to staff; two bridges never take the same command; a handoff adds `mark_handoff` (not for staff takeover); Return to bot adds `label_remove`; login and screen blockers pause only that Page and alert; a missing heartbeat alerts; Messenger and Telegram Pages are unchanged.
- **Bridge with Playwright** against the fake inbox: reads new messages once, skips unchanged rows, sends text with Sinhala and emoji, sends a picture, marks unread and adds the label, stops on a login page, reports a missing screen part.
- **Acceptance T24** in the full test stack with the fake inbox: a greeting with the name and the numbered list; `2` and the button words both work; an image and a request for a person go to staff, unread, with the label; a staff message takes over; Return to bot removes the label; a lost login pauses only this Page.
- `make ci` installs Playwright's Chromium for these tests. The bridge's packages are an optional group (`fbweb`), so the Docker image does not grow.

## 10. Build stages

These would be added to the implementation plan as B5, S30, and S31.

### B5. Bridge computer and account [HUMAN]

| # | Task | Notes |
| --- | --- | --- |
| B5.1 | Choose the staff account. Make sure it has full access to the Page's messages in Business Suite, and that its owner is ready to enter login codes. | The account's owner should know the risk in §11. |
| B5.2 | The bridge computer: Mac or Windows, Chrome installed, never sleeps, the screen may lock but the user stays logged in. Same computer as the bot is fine. | For the checks, the Mac is enough. |
| B5.3 | Before go-live: turn off the real Page's own automatic replies in Business Suite, so customers do not get two answers (MSG-06). | As S20 step 3. |

### S30. Messenger by browser (temporary)

**Goal:** a browser Page gets the same automated replies as a Messenger API Page, sent by typing in Business Suite, with handed-off chats unread and labelled.  
**Prerequisite:** B5.1, B5.2.

| # | Task | Output |
| --- | --- | --- |
| 30.1 | **Checks on the test Page first**, with a throwaway script (`scripts/fbweb_probe.py`, not shipped), the staff account, and a tester's account as the customer. Answer the questions in §10.1. Record what was found, with names and ids removed. **Stop and ask the user** if check 1, 3, 4, or 6 fails. Adjust this plan for any other difference. | `Docs/fbweb-feasibility.md` |
| 30.2 | Move this plan into the requirements (new WEB IDs, version 2.12) and the technical design (new §33, version 1.42); add B5, S30, S31 to the implementation plan. Save old copies first. | updated docs |
| 30.3 | Migration 0014 (§7.1), the secret setting, and the blocker kinds. Test the migration on a copy of the dev database: other Pages unchanged. | migration, config |
| 30.4 | Endpoints (§7.2), bubble normalization, and the heartbeat. Fake inbox page. | |
| 30.5 | `app/fbweb/client.py`: the command queue with the deadline and cancel rules (§5.1), files by download (§5.2), and the channel choice in the send handler. | |
| 30.6 | Buttons as a numbered list in sending, the number and button-words matching before rules (§5.3), and the editor's length check. | |
| 30.7 | Handoff and Return to bot commands (§6). Alerts and Spend wording (§7.3). | |
| 30.8 | The bridge (§4): login command, loop, `selectors.py`, local memory, speed limit, heartbeat, typing and files. | |
| 30.9 | Dashboard (§7.4). Runbook: install and start the bridge, log in, what to do when it says login needed or screen changed, what staff do (unread chats, the label, Return to bot), and how to stop it. | runbook section |
| 30.10 | Tests (§9) and acceptance T24. Then a scripted session on the test Page with the API Page paused (so only one path answers): greeting with name and the list, a number and button words, a language switch, an image, a request for a person, a staff reply, Return to bot, a picture and a recording, logging out on purpose and resuming. | backlog results |

**Done when:** T24 passes, the scripted session passes on the test Page, Messenger API and Telegram behaviour is unchanged, and the stage gate passes.  
**Tag:** `stage-30`.

### 10.1 Questions S30.1 answers

| # | Question | If the answer is no |
| --- | --- | --- |
| 1 | The staff account logs in inside the bridge's Chrome and stays logged in after a restart and after 24 hours. | Stop and ask the user. |
| 2 | The Messenger tab of the inbox can be opened by an address, and the chat list shows name, preview, time, and unread for each row. | Find another way to the list, then go on. |
| 3 | A chat's id in the address stays the same for one customer (after reload, a day later) and differs between customers. | Stop and ask the user (customers could not be told apart). |
| 4 | Each bubble can be read: incoming or outgoing, full text with Sinhala and emoji, and the kind of attachment. | Stop and ask the user. |
| 5 | Leaving a chat open hides new messages in it, or not, and which view to go back to. | Change §4.1 step 6. |
| 6 | Text with new lines, Sinhala, emoji, and a link is sent exactly, and the new bubble can be seen. | Stop and ask the user. |
| 7 | A picture, a video, and an MP3 or M4A file can be sent through the file chooser. | Hand off messages with that kind of file. |
| 8 | Mark as unread and adding or removing a label work by clicking, and staff see them on phone and computer. | Use only the one that works. |
| 9 | What Business Suite shows when the 24 hours have passed. | Record it; it becomes `permanent`. |
| 10 | The bridge reaches the webhook app on the same computer and through the tunnel. | Fix the address or the tunnel path. |
| 11 | Time from a customer's message to the reply, with one chat and with five chats at once. | Record it; tune the loop. |
| 12 | Any security check or warning from Facebook during a day of use. | Stop and ask the user. |

### S31. Browser pilot on the real Page (rules only)

**Prerequisites:** S30 done, B5.3, a running install, and the bridge logged in with the staff account.

1. Add the real Page as a browser Page. Copy the messages from the test Page (or import the CSV), check them, enable them, set a cap, and use `MODE=rules_only`.
2. Turn off the real Page's own automatic replies (B5.3).
3. Start the bridge. Send test messages from a staff phone.
4. Watch the first hours with the user: the queue, unread and labelled chats, reviews, alerts, and the bridge's speed.
5. Daily until Meta verification passes: review all replies, fix triggers and messages, and check for any Facebook warning on the staff account.

**Done when:** the pilot meets the first-response and quality targets (requirements §1), or the user decides what to change, or Meta verification passes (then §12).

## 11. Risks

| Risk | What could happen | What we do |
| --- | --- | --- |
| **Meta's rules** | Meta does not allow automated use of its website. It could warn, limit, or lock the staff account, and in a bad case the Page. | Visible Chrome, normal speed, short pauses, a speed limit, one computer and one network. Watch for warnings daily. Stop at the first warning and ask the user. |
| **Staff account** | That person could lose their own Facebook account (user's choice, 2026-12-20). | The owner knows the risk before B5.1. Switching later to a separate account needs only a new login. |
| **Facebook changes its screen** | The bridge stops reading or sending. | Everything it looks at is in one file. It notices, pauses the Page, and alerts. Staff answer by hand until it is fixed. |
| **Security checks** | Facebook asks for a code or a check, and the bridge stops. | It pauses the Page and alerts *Login needed*. A person logs in again with `bridge login`. |
| **Speed** | One window does one thing at a time. At busy times replies are slower. The October data shows about 200 new chats and 780 customer messages a day. | Measure in S30.1 check 11. Commands go before inbox reads. |
| **Bot and person on one account** | A staff message could be taken for the bot's, or the other way. | The bridge's own sent list decides (§4.2). Only an exact copy within 15 minutes counts as the bot's. |
| **Computer off or asleep** | No automated replies. | Heartbeat alert after 2 minutes. Staff answer as today. |
| **No carry-over** | Browser chats use a different customer id than the API. | At the switch, staff see older chats in Business Suite as always; the bot starts fresh (§12). |

## 12. When Meta verification passes

1. Do S20 for the real Page: connect it through the API with its own messages (copy them from the browser Page).
2. Pause the browser Page, then stop the bridge.
3. Delete the bridge's Chrome profile folder and its secret.
4. Remove the browser Page in the dashboard. Its conversations stay for history until the retention purge.
5. Later, in its own branch: delete `app/fbweb/`, the `fbweb` endpoints, the fake inbox and its tests, and add a migration that drops `fbweb_commands` and the `fbweb` channel. Log it in the backlog.

## 13. Open points for the user

- None blocking. If S30.1 fails check 1, 3, 4, 6, or 12, we stop and ask.
