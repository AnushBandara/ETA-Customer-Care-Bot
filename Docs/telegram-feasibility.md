# Telegram Business: feasibility results (S28.1)

**Date** 19 December 2026 · **Design** [technical-design.md](technical-design.md) §32.2 · **Requirements** §3.2, step 1a

What the real Telegram platform did on a test setup, before building S28. Names, IDs, tokens, and message text are left out.

## Setup

- **Business account:** the user's own Telegram account, **without Premium**. The macOS app (13.3) shows Telegram Business only behind Premium and has no free "Chat Automation" menu. So the bot was connected through Telegram's client API (Telethon, `account.updateConnectedBot`), signed in by the user in their own Terminal with a login code, and signed out afterwards. Rights: reply and mark as read. Chats: one chosen test person only.
- **Bot:** `@eta_test_support_bot`, made in BotFather. Business Mode is now called **Secretary Mode** in BotFather; `getMe` then shows `can_connect_to_business: true`.
- **Customer:** a second account, the test person.
- **Tool:** `scripts/tg_probe.py` (standard library, long polling with `getUpdates`, prints no text, names, or token).

## Results

| # | Question (design §32.2) | Result |
| --- | --- | --- |
| 1 | Connecting and replying without Premium | **Yes.** Telegram accepted the connection on a non-Premium account, and replies went out. A connection must manage at least one chat: with none, Telegram answers `BUSINESS_RECIPIENTS_EMPTY`. |
| 2 | Staff messages reach the bot | **Yes.** A message typed by the owner arrives as `business_message` with `from.id` equal to the connection's user id (and not the chat id). A customer's message has `from.id` equal to `chat.id`. |
| 3 | The bot's own sends come back | **No.** No `business_message` arrived for the bot's own sends within 15 seconds. As planned, an uncertain send always goes to staff (§32.6). |
| 4 | Button taps | **Yes.** Inline callback buttons show under a business message, and each tap arrives as `callback_query` with the `data`, `message.business_connection_id`, and `message.sender_business_bot`. `answerCallbackQuery` succeeds. The customer sees nothing more until the bot replies. (The answer was sent as a direct call; answering inside the webhook response is checked in S28.3.) |
| 5 | Mark as read shows | **Yes.** `readBusinessMessage` on the latest customer message cleared the unread badge on the owner's Mac and phone, and the customer saw the read ticks. |
| 6 | Voice formats | **MP3 and M4A both work with `sendVoice`:** they arrive as voice notes and play. JPEG with `sendPhoto` and MP4 with `sendVideo` work. Sending a picture again by its `file_id` works without uploading. |
| 7 | Disconnected or paused | Disconnecting sends `business_connection` with `is_enabled: false` and no rights. After that, `sendMessage` and `readBusinessMessage` answer **400 `BUSINESS_CONNECTION_INVALID`**. Telegram's per-chat pause was not tested (the macOS app hides the Business settings behind Premium). |
| 8 | Customer's first name | **Yes,** `from.first_name` is present on every customer message. |
| 9 | Updates | `getUpdates` with `allowed_updates` delivered `business_connection`, `business_message`, and `callback_query`. Webhook delivery is checked in S28.3 and the S28.9 session. |

Message kinds seen from the customer: `text`, `photo`, `sticker`, `voice`. Fields seen:

| Update | Fields |
| --- | --- |
| `business_connection` | `id`, `user`, `user_chat_id`, `date`, `rights`, `is_enabled`, `can_reply` (older field) |
| `business_message` | `business_connection_id`, `chat`, `date`, `from`, `message_id`, and the content (`text`, `photo`, `sticker`, `voice`) |
| `callback_query` | `id`, `from`, `chat_instance`, `data`, `message` (with `business_connection_id`, `sender_business_bot`, `reply_markup`) |

## What changes in the design

- §32.2: the results above. Nothing that the workflow depends on failed, so the build goes on.
- §32.5: a staff message is `from.id == connection user id`; a customer message is `from.id == chat.id`.
- §32.6: 400 `BUSINESS_CONNECTION_INVALID` maps to `permission` and the `TG_DISCONNECTED` blocker. MP3 and M4A use `sendVoice`. Buttons are on.

## Still open

- **How ETA's account connects the bot without Premium.** The macOS app shows it only with Premium. Options, for the user to decide before S29: a newer phone app that offers the free path, the same client-API step used here (run once by the account owner), or one month of Premium for the setup. Recorded in `futurework.md`.
- Telegram's per-chat pause by the owner (only reachable with the Business screens).
