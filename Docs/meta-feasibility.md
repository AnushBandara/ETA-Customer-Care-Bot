# Meta feasibility on the test Page (plan B3)

**Date** 11 November 2026 · **Graph API** v27.0 · **Mode** `rules_only`

What the real Meta platform does, checked on the test Page before S19. IDs, tokens, and names are left out or shown as placeholders.

## Setup

- **App:** "Temp ETA Support Bot", in development mode, under the developer's own business portfolio. Only people with a role on the app (or the Page) can reach the bot. The real ETA Page will use a separate app under the client's portfolio.
- **Page:** "ETA Support Test", a separate test Page. The tester messaged it from their personal Facebook account (app admin).
- **Token:** a Page token from the Messenger API Settings, with no expiry. Data access renews when an admin uses the app within 90 days. Scopes: `pages_messaging`, `pages_manage_metadata`, `pages_read_engagement`, `pages_show_list`.
  - **Generate** only includes scopes the admin has approved in a Facebook login dialog. Adding a permission to the use case is not enough. To get the dialog, use the Graph API Explorer: pick the app, add the permissions, then **Generate Access Token**. Then generate the Page token again.
- **Tunnel (since 2026-11-23):** the named tunnel `eta-test` on ETA's Cloudflare account, `https://hooks-test.etabets.com/webhooks/meta`, run by the `cloudflared` service with a token (design §3.3). The quick tunnel below was used before that; it died after a QUIC drop on 2026-11-21.
- **Tunnel (until 2026-11-22):** a Cloudflare quick tunnel (no account or domain) in a container on the `edge` network:
  ```
  docker run -d --name eta-quick-tunnel --network eta-support_edge \
    cloudflare/cloudflared:2025.11.1 tunnel --no-autoupdate --url http://webhook:8001
  ```
  - The random `*.trycloudflare.com` address changes on every start.
  - The app webhook was registered by API: `POST /{app-id}/subscriptions` with an app token, object `page`, the four fields of design §7.2, the callback URL, and the verify token.
  - The test Page was subscribed to the same four fields in the app dashboard.
- **Version:** `GRAPH_API_VERSION=v27.0`, the newest. `v28.0` answers code 2500, "Unknown path components".

## Results

| # | Check | Result |
| --- | --- | --- |
| 1 | Webhook verification and signed POST | ✅ **Challenge:** with the token it echoes the challenge; without it, 403. Through the tunnel every other path is 404. **POSTs:** all signed with the app secret and accepted. They reached the webhook about 2 s after the customer sent. |
| 2 | Send with quick replies; echo `metadata` | ✅ **Send:** `POST /me/messages` with `messaging_type: RESPONSE`, `metadata: "ob:<id>"`, and quick replies. **Echo:** it returns `message.metadata = "ob:<id>"` and `app_id` = our app, so it is stored as `echo_bot`. **Buttons:** quick-reply payloads (`BTN:...`) arrive as `message.quick_reply.payload`. **Timing:** the first reply took about 6 s (1.5 s debounce plus the name lookup); replies after a button took about 3 s. |
| 3 | Profile `first_name` | ✅ `GET /{psid}?fields=first_name` works with `pages_messaging` for a user with an app role. The first reply used the name. Live users need App Review (B1.4). |
| 4 | Custom labels | ✅ **Terms:** until a Page admin accepts the contact-label terms, every label call answers code 2, subcode 2018344, "Privacy ToS not accepted". The link in that error only opens the Business Suite inbox. Adding any label to a chat there accepts the terms. **List:** `GET /{page}/custom_labels` works. **Create:** `POST /{page}/custom_labels` works. **Assign:** `POST /{label-id}/label {user: psid}` works but needs `pages_manage_metadata`; without it the answer is code 100, "Unsupported request - method type: post". **Remove:** `DELETE /{label-id}/label?user=` works. **Read:** `GET /{psid}/custom_labels` returns a contact's labels. **Business Suite:** labels set by the bot show up in the inbox, next to the staff's own labels, and staff labels are untouched. **Bot flow:** the app's `labels sync` created the four approved labels and back-filled `Human Needed`. Return to bot removed it. |
| 5 | Messenger profile | ✅ / open. **API:** `POST /me/messenger_profile` set Get Started (`GET_STARTED`) and the persistent menu (Talk to a person, සිංහල, Singlish, English); a read-back matches. No ice breakers are set yet (the `ice_breakers` setting is empty). **Phone:** the menu did not show yet in the tester's Messenger app. Recheck on another device or later (`futurework.md`). |
| 6 | Staff reply in Business Suite | ✅ **The echo:** it arrives with `app_id` 263902037430900 (the Business Suite inbox), so it is stored as `echo_staff`. **Takeover:** a handoff with `STAFF_TAKEOVER` opened and the bot stayed silent. **Return to bot** in the dashboard removed `Human Needed`, and the next opener got a reply. `IGNORED_ECHO_APP_IDS` stays empty. |
| 7 | Conversation Routing | ✅ (test Page). With the Page's default settings, the app receives every message and can reply, and staff replies arrive as echoes. No default-responder or handover setup is needed. Recheck the **real ETA Page** (its routing, greetings, and automations) in S20, as MSG-06 asks. |
| 8 | Business Suite deep link | ❌ No stable link from a PSID. A chat's address is `business.facebook.com/latest/inbox/messenger?asset_id=<page>&selected_item_id=<id>&thread_type=FB_MESSAGE&mailbox_id=<page>`. The `selected_item_id` is neither the PSID nor anything the webhook provides. The design §16.3 fallback stays: the dashboard shows the name and the `Human Needed` label, which staff find in the labeled inbox. |
| 9 | Error codes (rate limit, outside the window) | Not reproducible on a quiet test Page in one session. The codes from Meta's documentation stay: rate limits 4, 17, 32, 613; temporary 1200; outside the window 10 with subcode 2018278; unavailable 551; token 190. A failed send keeps the code in `error_code`, so the first real case can be compared (`futurework.md`). **Newly seen:** 2 with 2018344 (label terms, now an admin `permission` outcome); 100 for a label call without permission (ends `failed_permission`); 2500 for an unknown version. |
| 10 | Ad referral; is the opener an ad template? | Not tested: it needs an ad, or a permitted test event, on the test Page. Check it during the rules-only pilot (S20) from the first real ad messages (`referral` events and the opener's shape), or with a small test ad (`futurework.md`). |

## Changes from these results

- `GRAPH_API_VERSION=v27.0`, in `.env` and `.env.example`.
- `app.meta.errors` names code 2 with subcode 2018344 as `label_terms_not_accepted`, an admin `permission` outcome. Label rows go to `failed_permission` and the `label_permission` alert fires.
- Caddy sends `Referrer-Policy: same-origin`. With `no-referrer`, every browser login was refused (design v1.20).
- No fake changed: what was checked matches the fakes, and the new label-terms error can be scripted like any other Meta error.

## Files in messages (S25.1, 21 November 2026)

Checked on the same test Page with the dev bot, plan S25.1, design §27.

- **Upload:** `POST /{page-id}/message_attachments` with the Page token, `is_reusable: true`, and the file as `filedata`, answered `{"attachment_id": ...}` for a JPEG, a PNG, an MP4, an MP3, and an M4A. Small files took 1–2 s; the 60 KB MP4 took 6 s, which is why files are uploaded ahead of time.
- **Sending:** a real reply (`file test`) went out as four bubbles in order: text, picture, video (plays, 4 s), and voice (M4A, shown as a voice player). Each bubble's echo carried its own `metadata` (`ob:<id>:0` to `:3`); file echoes have no text.
- **Buttons:** a picture sent with `quick_replies` was accepted (200), so buttons on a last file bubble work.
- **Stale or unknown attachment id:** HTTP 400 with code **-1, subcode 2018012** ("Unexpected internal error"), not code 100. The bot treats that subcode (and code 100) as a refused saved copy and uploads the file again.
- The temporary test message was archived afterwards.
