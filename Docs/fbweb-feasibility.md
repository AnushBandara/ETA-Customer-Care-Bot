# Messenger by Browser: Feasibility Checks (S30.1)

**Date** 20 December 2026 · **Plan** [messenger-browser-plan.md](messenger-browser-plan.md) §10.1  
**Setup** A test Page (id 1078683011987726, confirmed by the user as a test Page with no real customers), the staff account logged in by its owner, one tester's account as the customer. Chrome 159 on the Mac, started normally with its own profile (`secrets/fbweb-profile/`) and a local debugging port; the throwaway script `scripts/fbweb_probe.py` connects to it with Playwright 1.66 over CDP. No names or message text are recorded here.

## Results

| # | Check | Result |
| --- | --- | --- |
| 1 | Login stays after a restart and after 24 hours | ✅ **Restart:** Chrome closed and reopened with the same profile; still logged in, no security check. ⏳ **24 hours:** checked on 2026-12-21. |
| 2 | Chat list readable | ✅ Each row is `[data-maiba-contact-id]` with `data-maiba-contact-type="fb_user"`. The last message's exact time is `abbr[data-utime]` (Unix seconds). The name and preview are plain text. **Unread** shows as font weight 700 on the name and preview (400 when read). Opening `.../latest/inbox/messenger?asset_id=<page>&mailbox_id=<page>` lists only Messenger chats. |
| 3 | Fixed id per customer | ✅ `data-maiba-contact-id` equals `selected_item_id` in the address, and is the same after a Chrome restart. ⏳ The next day: checked on 2026-12-21. |
| 4 | Reading bubbles | ✅ Each bubble is `[data-message-id]` inside the region *Message list container…*. The id is Meta's message id (`mid.$…`), so it is a fixed key. A bubble the bridge just sent first has a temporary number id, replaced by `mid.$…` within about 2 seconds. **Direction:** the bubble's centre left or right of the region's centre. **Text:** the first `div[dir=auto]` of the bubble: text nodes, `<br>` for new lines, emoji drawn as `<img alt="🙂">`. Link preview cards and files sit outside it. Sinhala, emoji, and U+200B read back exactly. **Kinds** (from `aria-label`s inside the bubble): picture `Image attachment: …`; voice note `Voice Message`; video `Video player`; sticker: its own name (for example `Coffee`), no text. Any bubble with no text is an attachment. |
| 5 | Open chat and new messages | ✅ Business Suite always has a chat open, even when the address names none. A new message in the **open** chat still turns the row bold (unread) and changes its `data-utime`; it stays unread (checked 20 seconds later). So the bridge does not need to leave a chat. Opening a chat does **not** mark it read either: after a reply the bridge clicks **Mark as Read**. |
| 6 | Sending text | ✅ `keyboard.insert_text` per line, Shift+Enter between lines, Enter to send. The text arrived exactly (new lines, Sinhala, U+200B, emoji, link). The bubble appeared in 0.1 s. |
| 7 | Sending files | ✅ **Attach a file** opens the file chooser. A JPEG sent with Enter. A video and audio files wait in the reply box until the **Send** button is clicked; Enter does not send them. So the bridge always clicks **Send**. MP4 plays as a video. **MP3 and M4A both arrive as voice messages** (`Voice Message`), so recordings can stay voice notes. |
| 8 | Unread and labels | ✅ **Mark as Unread** and **Mark as Read** are buttons in the chat header. **Labels** first need a Page admin to accept the *Page Contact Terms of Service* once (a pop-up; done by the account owner on 2026-12-20). Then: click the **Add label** box in the right panel, type `Human Needed`, press Enter. It creates the label if missing and adds it. The label's **clearLabel** button removes it. Staff saw the label on another device. |
| 9 | After 24 hours | ⏳ Needs a chat with no customer message for 24 hours; checked on 2026-12-21. |
| 10 | Reaching the bot | ✅ **Tunnel:** `https://hooks-test.etabets.com` answers from the Mac. **Same computer:** the webhook port is not published to the Mac today; S30 publishes it on `127.0.0.1:8001` only. |
| 11 | Speed | Partly: a new customer message showed in the list on the next read; a sent text appeared at once and got its real id in about 2 s. Five chats at once needs more testers: measured in the S30.10 session. |
| 12 | Facebook warnings | ⏳ None so far (about 1 hour of use). Checked over the day, on 2026-12-21. |

## Screen changes found in the S30.10 session (same day, evening)

- **Opening a chat no longer changes the address.** The id is no longer added as `selected_item_id`, and a chat opened by its address stays empty. The bridge now clicks the row and reads the open chat's id from its links on the screen (`a[href*="selected_item_id="]`). A chat not in the loaded list cannot be opened.
- **The "Add label" box has no name**, only a placeholder. It also loads a moment after the chat. The bridge finds it by the placeholder and waits for it.
- **A photo's caption** shows a moment after the photo, with the same row time. The bridge reads a chat again while its row time is under 10 seconds old.

## Changes to the plan (v0.3)

- **Event key:** `web:<message id>` (Meta's `mid`) instead of a counted sequence. A bubble with a temporary number id is skipped until it has its `mid`.
- **Customer id:** `data-maiba-contact-id`.
- **Finding new messages:** compare each row's `data-utime` with the last one seen. No need to leave a chat.
- **After a reply:** click **Mark as Read**, so answered chats are read and handed-off chats stay unread.
- **Files:** always click **Send**. Recordings go out as voice messages.
- **Labels:** one-time human step to accept the Page Contact terms (added to B5).
- **Chrome:** the bridge starts the installed Chrome normally with a local debugging port and connects to it, instead of Playwright launching Chrome. `navigator.webdriver` is false this way.
- **Local bot:** publish the webhook on `127.0.0.1:8001` for a bridge on the same computer.
