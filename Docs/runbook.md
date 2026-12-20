# ETA Support Bot: Operator Runbook

This is the guide for the person who looks after the support bot's computer. You do not need to be a developer. Follow the steps in order and copy the commands exactly.

**Version** 1.10 · **Date** 20 December 2026 (1.10: Facebook by browser, until Meta approves the app; 1.9: Telegram accounts; 1.8: add the AI price at install; 1.7: the Oracle cloud server; 1.6: tunnel token from Cloudflare; 1.5: menu on the left, per-day charts; 1.4: choose the language detector; 1.3: translate to English first; 1.2: pictures, videos, and voice files in messages; 1.1: several Facebook Pages, added languages)

---

## 1. What runs on this computer

The bot answers Facebook Messenger customers with approved messages and hands everything else to staff. It runs as a set of programs (containers) inside **Docker Desktop**:

| Part | What it does |
| --- | --- |
| `postgres` | The database. Everything important is stored here. |
| `redis` | A short-term job list. Nothing in it needs a backup. |
| `webhook` | Receives new messages from Meta through the tunnel. |
| `dashboard` | The staff website, `https://<dashboard name>` on the office network. |
| `caddy` | Gives the dashboard its secure (HTTPS) address. |
| Workers and `beat` | Do the work: decide replies, send them, back up, check health. |
| `cloudflared` | The tunnel that lets Meta reach the `webhook`. |

**How to type a command.** Open a terminal in the project folder:

- **Windows:** open the project folder in File Explorer, click the address bar, type `powershell`, and press Enter.
- **macOS:** open Terminal, type `cd ` (with a space), drag the project folder onto the window, and press Enter.

Every command below starts from that folder.

**Who to call.** If a step fails, or this guide says "tell the developer", stop and contact the developer. Do not try other commands.

---

## 2. Every day

1. Open the dashboard. The menu on the left shows the state at a glance on every page. On a phone, tap the menu button at the top left to open it.
   - The **light** at the bottom of the menu says **Automation on** (green) when every Page is answering, or **Automation stopped** (red). Point at it to see which Page stopped and why. Click it to open **Spend and controls**.
   - With more than one Page, the **Showing** box above the light chooses which Page the lists show (**All Pages**, or one Page). Your choice is kept on this computer.
   - A red number on **Queue** is the customers waiting for a person. A grey number on **Reviews** is replies waiting to be checked.
   - Your name is at the bottom. Its menu has **Dark theme** or **Light theme** and **Sign out**. The dashboard follows the computer's setting until you pick one.
2. Look at the **Overview** page.
   - The **health strip** should show recent heartbeats, a recent webhook event, and no old jobs.
   - A red **banner** means an alert is active. See section 9.
   - The **Per day** chart shows customer messages, auto-replies, and handoffs for each day. A sudden drop in auto-replies next to steady customer messages is worth a look. Point at a day to see its numbers, or open **Show as a table**.
3. Read the staff **Telegram** group. Alerts go there too. They never contain customer details.
4. If the computer restarted (Windows Update or a power cut), follow section 8.

### Edit the messages in a spreadsheet

Use this to change a lot of wording at once, or to add many messages.

Each Page has its own messages, so a file is for one Page. Its language columns are that Page's languages.

1. Choose the Page in the box at the top, open **Messages**, and press **Export CSV**. Open the file in Excel or Google Sheets. Sinhala letters show correctly.
2. Change the cells. Each row is one message. You may delete columns you do not need to change (keep `key`). Leave the `status` column alone: it is only for your information.
3. Save as **CSV UTF-8** (in Excel: Save As, then "CSV UTF-8"; in Google Sheets: File, Download, Comma-separated values).
4. Open **Messages**, press **Import CSV**, choose the Page and the file, and press **Check the file**. The page lists what would change. Nothing is saved yet. If anything is wrong, it names the row, and nothing is imported.
5. If the list is what you expect, press **Save these changes**. A changed message that is switched on goes live at once. New messages start switched off: open each one and press Enable when it is ready.

### Add pictures, videos, or voice files to a message

An administrator does this in the message editor.

1. Open **Messages**, open the message, and press **Edit**.
2. Under each language, press **Add files** and choose up to 3 files: pictures (JPG, PNG, GIF), videos (MP4), or voice files (MP3, M4A), each at most 25 MB. To send the same files in every language, tick **Use the same files for all languages**; the first language's files are used.
3. Choose **Text before files** or **Files before text**. A language may have files and no text, for example a voice note.
4. To change the order, type the numbers in **Order**. To take a file out, tick **Remove**.
5. Press **Save new version**. Press **Preview** to see the bubbles as a customer will. Changes to a message that is switched on go live at once, and the bot sends the files to Facebook in the background.

The spreadsheet shows which files a message has, but files are added only here: importing a spreadsheet keeps a message's files. Files are kept in the database, so the backups include them.

If a file cannot be sent, the bot stops that reply and puts the chat in the **Queue**, so a person can finish it.

### Translate to English first (for a language the AI handles poorly)

The AI can read a customer's message after it is translated into English. The reply is still the normal message in the customer's language. It is off until it has been tested.

1. Ask the developer to run the test with translation for that Page (it takes a few minutes and costs a few cents).
2. Open **Pages**, open the Page. In the language table, the **Translate to English first** column shows when it was tested and how often it was right, or **never tested**.
3. Tick it for the language (the AI must be on for that language too) and press **Save**.

Staff then see an **English translation (by the bot)** on the review and conversation screens. If a translation fails, the AI simply reads the original. Translation costs appear on **Spend** under the translation model.

### Choose how the bot finds a customer's language

Each Page chooses its **Language detection** (open **Pages**, open the Page, below the language table):

- **Word lists** (the default): free, instant, and nothing is sent outside. Short or mixed messages ("hari", "ok bro") are often left unclear.
- **AI when the word lists are unsure**: only the unclear messages are sent to a small AI (Jev), which names the language. Best for most Pages.
- **AI for every message**: every customer message is sent to the AI. Costs more, and each reply waits about half a second longer.

The AI only sees the message with names, phone numbers, and links removed, and only picks one of the Page's languages. Each check costs about $0.00002 and counts toward the Page's budget. If the AI fails, takes more than 2 seconds, or the budget is spent, the word lists answer as before. Button taps, menu taps, and pictures are never sent, and a language the customer picked in the menu always wins.

Next to each choice the screen shows the last test. To run the test again (a few minutes, a few cents), the developer runs, in `worker-bg`, `python -m app.evaluation.detect_eval --split tune --detector ai_unsure` (and `words`, `ai_always`). Staff see **found by the AI** next to the language on the review and conversation screens. Detection costs show on **Spend** as the detection model with the result **detected**.

### Add a Facebook Page

An administrator does this in the dashboard. No restart is needed.

1. In the Meta app (Messenger settings), make a **Page access token** for the new Page. Copy it.
2. Open **Pages**, paste it under **Connect a Page**, and press **Connect**. The bot checks the token with Meta, starts listening to the Page, and sets up its labels and menu. The token is stored locked and never shown again.
3. The new Page stays quiet until it has a budget: on **Spend**, set its monthly cap. Also raise the live AI key's budget on Vercel to at least the total of all the caps (the Spend page shows that total).
4. Add the Page's messages: write them, copy them from another Page (open a message, then **Copy to Page**), or import a spreadsheet.
5. Open the Page on **Pages** to choose its languages, its start message, and the languages where the AI may choose a message. Leave the AI off for a language until it has passed a test.

To add a **language** (for example Tamil), use **Add a language** on the **Pages** screen, then tick it on the Page and write that language's version of each message. To pause one Page, open it and press **Pause this Page**. **Remove** stops a Page for good; its history stays.

### Add a Telegram account

Customers write to the business's Telegram number, and the bot answers in that account's name. Each Telegram account works like a Page here: its own messages, languages, budget, and pause.

**Once per install** (the developer or the person who installed the bot):

1. In Telegram, open **@BotFather** and make a new bot for customers (`/newbot`). Do not reuse the alerts bot. Then `/mybots` → the bot → **Bot Settings** → **Business Mode** (it may be called **Secretary Mode**) → turn it on.
2. Put the bot's token, alone on one line, in `secrets/telegram_customer_bot_token.txt`. `secrets/telegram_webhook_secret.txt` already holds a random secret (made at install); keep it.
3. In Cloudflare, on the tunnel's public hostname, add a second path: `webhooks/telegram`, service `HTTP`, URL `webhook:8001` (the same as `webhooks/meta`).
4. Run `docker compose up -d --force-recreate`, then:

        docker compose exec webhook python -m app.tools.telegram set-webhook --url https://hooks.<your domain>/webhooks/telegram
        docker compose exec webhook python -m app.tools.telegram info

   `info` should show that address and `waiting updates: 0`. A **last error** line means Telegram cannot reach the bot: check the tunnel path.

**For each Telegram account:**

1. The account owner connects the bot in the Telegram app: **Settings → Telegram Business → Chatbots**, enter the bot's username, and choose **All chats** (excluding contacts if they like). Give it the right to **reply** and to **mark messages as read**. Telegram may ask for Premium for this screen; for ETA's live account, ETA takes Premium for this step.
2. In the dashboard, open **Pages**. The account appears under **Telegram accounts waiting**. Check it is the account you expect (anyone can add the bot), then press **Approve**. Press **Ignore** for an account you do not know; its messages are never saved.
3. The account stays quiet until it has a budget: on **Spend**, set its monthly cap.
4. Add its messages: copy them from a Facebook Page (open a message, then **Copy to Page**) or import a spreadsheet. Pictures over 10 MB are refused on Telegram.
5. Send a test message from another Telegram account and check the reply.

If the owner turns the bot off or takes away its right to reply, the account pauses and an alert says so. After they turn it back on, the account appears again under **Telegram accounts waiting** (Telegram treats it as a new connection): an administrator presses **Approve** there, then resumes it on **Spend**. To stop for good, **Remove** it on its Page screen, and also remove the bot in the Telegram app.

### What staff do with Telegram chats

- Chats the bot answered are marked **read** in the Telegram app. Chats that need a person stay **unread**. Staff open the unread chats in the Telegram app on the business account and reply there.
- When staff type in a chat, the bot stops answering that customer, as on Facebook. To give the chat back to the bot, use **Return to bot** in the dashboard.
- Do **not** use Telegram's own button to pause the bot inside a chat. Use the dashboard instead; otherwise the bot's replies fail and go to staff.

### Facebook by browser (until Meta approves the app)

Until Meta finishes the business check, the bot can answer a Facebook Page through a normal Chrome window logged in to Meta Business Suite. A small program (the **bridge**) reads new messages there and types the bot's replies. It is **temporary**.

**Know the risk first.** Facebook does not allow programs on its website. The staff account used in the Chrome window could be locked. The account owner must agree to this. If Facebook shows any warning, stop the bridge (press Ctrl+C in its window) and tell the developer.

**Once, on the computer with Chrome** (the same computer as the bot, or another one):

1. Install Google Chrome and `uv` (section 4). In the bot's folder, run `uv sync`.
2. Put the same secret as the bot in `secrets/fbweb_secret.txt` (on the bot's computer it is made at install; copy the file).
3. Make a file `.env.bridge` in the bot's folder with three lines (the Page ID is a number: Page settings, About):

        FBWEB_BOT_URL=http://localhost:8001
        FBWEB_PAGE_ID=<the Facebook Page ID>
        FBWEB_SECRET_FILE=secrets/fbweb_secret.txt

   On another computer, use the tunnel address instead of `http://localhost:8001`, and add the path `webhooks/fbweb` to the tunnel in Cloudflare (as `webhooks/meta`).
4. Log in once:

        uv run --env-file .env.bridge python -m app.fbweb.bridge login

   A Chrome window opens. The account owner logs in to the staff account, enters any code Facebook asks for, chooses **Save browser** or **Trust this device** if asked, picks the Page, and opens its **Messenger** inbox. If a **Page Contact Terms** pop-up shows, a Page admin accepts it (labels need it). Leave the window open.

**In the dashboard (an administrator):**

1. Open **Pages**, fill in **Add a Facebook Page (browser)** with the Page ID and a name, and press **Add**.
2. On **Spend**, set the Page's monthly cap.
3. Add its messages (copy them from another Page or import a spreadsheet). Buttons go out as a numbered list; customers type the number or the button's words.

**Start the bridge** (every time the computer starts):

        uv run --env-file .env.bridge python -m app.fbweb.bridge

Keep its window and the Chrome window open. Do not use that Chrome window for anything else.

**The start check** (after every start or login), on the Page's screen in the dashboard:

1. Press **Turn on (Test)**. In Test the bot reads and answers only one chosen chat.
2. Ask a tester to write to the Page from their own Facebook account. Within a minute it appears in **Test chat**: choose it and press **Save**.
3. Press **Send test reply**. Reload after a few seconds: it should say **Sent**. Check that it arrived on the tester's phone. The tester can also chat with the bot now.
4. Press **Start full automation**. The bot now answers every chat. Chats that wrote during Test are left for staff.
5. **Stop (back to Test)** pauses it at any time. **Turn off** stops the bridge from reading or sending; staff answer by hand.

**Random waits.** The **Random waits** box on the same screen sets how long the bridge waits between steps, so it does not act like a program. The defaults are fine; a short reply takes about 6 to 20 seconds.

**What staff do with these chats.** Chats the bot answered are marked **read** in Business Suite. Chats that need a person stay **unread** and get the **Human Needed** label. Staff reply in Business Suite as today; the bot then stops answering that customer until **Return to bot** in the dashboard, which also takes the label off.

**When something goes wrong:**

- **Login needed** (alert *Automatic replies are switched off*, Spend says the browser needs a new login): log in again in the Chrome window, then press **Resume** on **Spend**, then do the start check again.
- **Facebook's screen changed** (Spend says so): the bridge cannot find a button. Tell the developer; the fix is in one file (`app/fbweb/selectors.py`). Staff answer by hand meanwhile.
- **The Facebook browser stopped** (alert): the bridge or Chrome closed, or the computer slept. Start the bridge again (above). Customers still reach the Page; staff answer them in Business Suite.

**When Meta approves the app**, connect the Page the normal way (Add a Facebook Page, above), stop the bridge, and remove the browser Page on its screen. The browser Page's chats stay for reports.

---

## 3. Computer settings (once)

These settings keep the bot running day and night.

### Windows

1. Install **Docker Desktop** with the **WSL2** setting.
2. Give WSL at least 6 GB of memory. Create the file `C:\Users\<you>\.wslconfig` with:
   ```
   [wsl2]
   memory=6GB
   ```
3. Create a dedicated Windows user for the bot. Turn on automatic sign-in for it, and lock the screen by policy.
4. In Docker Desktop settings, turn on **Start Docker Desktop when you sign in**.
5. **Power plan:** never sleep and never hibernate. Turn off USB selective suspend. In Device Manager, open the network adapter's **Power Management** tab and turn off "Allow the computer to turn off this device". In the BIOS, set **power on after AC loss** (it may be called "Restore on AC power loss").
6. **Windows Update:** set active hours to cover working hours, and schedule restarts for a quiet time (for example 03:00). After a restart, follow section 8.

### macOS

1. Install **Docker Desktop**. In its settings, give it at least 6 GB of memory and turn on **Start Docker Desktop when you sign in**.
2. Create a dedicated user for the bot and turn on automatic login for it.
3. Stop sleep and restart after a power cut. In Terminal:
   ```
   sudo pmset -a sleep 0 disksleep 0 autorestart 1
   ```
4. Turn off automatic macOS updates that restart the computer. Update by hand at a quiet time, then follow section 8.

### Both

- Plug the computer and the internet router into a **UPS** (battery backup).
- Use a wired network cable, not Wi-Fi.
- Keep at least 100 GB free on the disk.

---

## 4. Install (once)

The developer usually does this with you.

1. Apply the computer settings in section 3.
2. Copy the project folder to the computer. In it, copy `.env.example` to `.env` and fill in every value. The developer gives you the values. `META_PAGE_ID` and `META_PAGE_ACCESS_TOKEN` may stay empty: Pages are added in the dashboard (step 7). Create the files in `secrets/` (the developer explains which). One of them, `secrets/page_token_key.txt`, is the key that locks the Page tokens: make it with
   ```
   openssl rand -base64 32 | tr '+/' '-_' > secrets/page_token_key.txt
   ```
   and keep a copy with the backup key (step 3). Without it, a restored database cannot use its Page tokens.
3. **Create the backup key.** This makes a key pair: a public key that encrypts backups, and a private key that is the only way to open them.
   ```
   docker compose run --rm --no-deps migrate age-keygen -o /backups/backup-key.txt
   ```
   - It prints `Public key: age1...`. Put that value after `BACKUP_AGE_RECIPIENT=` in `.env`.
   - Move the file `backups/backup-key.txt` **off this computer**: to two USB drives kept in different places, or the company password manager. Then delete it from the `backups` folder. Without this file, no backup can be restored. Anyone with it can read the backups.
4. Set up the tunnel (with the client's Cloudflare admin): in Cloudflare, **Zero Trust → Networks → Tunnels → Create a tunnel** (Cloudflared, name `eta-prod`). Copy only the token, and do not run the command Cloudflare shows. Add the public hostname `hooks.<domain>`, path `webhooks/meta`, service `HTTP`, URL `webhook:8001`. Save the token, alone on one line, as `secrets/tunnel_token.txt`. Make sure no redirect rule in Cloudflare covers that hostname.
5. Start everything:
   ```
   docker compose up -d --build
   ```
6. Create the first administrator. It asks for an email, a name, and a password:
   ```
   docker compose exec dashboard python -m app.tools.users create-admin
   ```
7. In the Meta app settings, set the webhook address to `https://hooks.<your domain>/webhooks/meta` and verify it.
8. Log in to the dashboard and connect each Page on **Pages** (see "Add a Facebook Page" in section 2). This also sets up its labels and Messenger menu.
9. On each staff computer, install Caddy's root certificate once, so the browser trusts the dashboard. The developer shows you where it is.
10. Load the first messages and the list of sensitive words (use your admin email). The messages arrive switched off:
    ```
    docker compose exec dashboard python -m app.tools.messages import seed/messages.yaml --user you@example.com --page <Page ID>
    docker compose exec dashboard python -m app.tools.sensitive import seed/sensitive_terms.yaml --user you@example.com
    ```
11. **Add the AI price.** The bot needs the price of the AI model to count what it spends. Without it, the first AI answer pauses every Page ("No price row for the configured model" on **Spend**). Use the values of `AI_PRICE_VERSION` and `AI_MODEL` from `.env`, and the model's price in millionths of a dollar per million tokens (the developer gives it; Jev: `42000` for $0.042):
    ```
    docker compose exec postgres psql -U eta -d eta -c "insert into model_prices (price_version, model, input_per_mtok, output_per_mtok, effective_from) values ('<AI_PRICE_VERSION>', '<AI_MODEL>', 42000, 42000, now())"
    ```
    If the output price is not known, use the input price again: it only makes the bot set aside a little more. Do the same for `TRANSLATE_…` and `DETECT_…` models if you switch those on.
12. Log in to the dashboard. On **Spend**, set each Page's monthly budget cap. On **Messages**, put in the real download link, check the wording, and switch the messages on. The bot does not reply to anyone until a cap is set.

---

## 5. Backups

**What happens by itself.** Every night at 02:00 (Sri Lanka time) the bot backs up the database, including the pictures, videos, and voice files of the messages, into the `backups` folder. The files are named like `eta-20261110T2030Z.dump.age` (the time is in UTC). They are encrypted. The bot keeps the newest backup of each of the last 14 days and of each of the last 8 weeks, and deletes older ones.

If a night's backup fails, the alert **backup_failed** appears after 26 hours.

**Your weekly job.** Copy the whole `backups` folder to an external drive, and keep the drive away from this computer. The files are encrypted, so this is safe.

**Make a backup now** (for example before a big change):
```
docker compose run --rm --no-deps migrate python -m app.ops.backup
```
It ends with `Backup written: /backups/eta-...-manual.dump.age`. Backups you make by hand (and the ones the upgrade makes, ending in `-pre-upgrade`) are never deleted automatically. Delete them yourself when you no longer need them, for example a month after an upgrade went well.

**Test a backup every three months.** This checks that backups really open, without touching the live system:

1. Copy the private key into the backups folder as `backups/restore-key.txt`.
2. Make a test database and restore the newest backup into it (use the real file name):
   ```
   docker compose exec postgres createdb -U eta eta_drill
   docker compose run --rm --no-deps -e DATABASE_URL=postgresql+psycopg://eta@postgres:5432/eta_drill migrate python -m app.tools.restore load /backups/eta-20261110T2030Z.dump.age --key /backups/restore-key.txt
   ```
   It should print `Restored eta-....dump.age`.
3. Remove the test database and the key:
   ```
   docker compose exec postgres dropdb -U eta eta_drill
   ```
   Delete `backups/restore-key.txt`.
4. Write the date and the result in your log. If step 2 failed, tell the developer.

---

## 6. Restore the database from a backup

Do this only when the database is lost or broken, and only with the developer's agreement. Customers get no automated replies until staff finish the checklist at the end.

1. **Stop the bot**, but keep the database running:
   ```
   docker compose stop
   docker compose up -d postgres redis
   ```
2. **Choose the backup**: normally the newest file in `backups`. If the `backups` folder is gone, copy the files back from the external drive.
3. **Bring the key**: copy the private key into the backups folder as `backups/restore-key.txt`. On a new computer, also put the saved `secrets/page_token_key.txt` back. Without it, open each Page on **Pages** after the restore and paste its token again.
4. **Load the backup** (use the real file name):
   ```
   docker compose run --rm --no-deps migrate python -m app.tools.restore load /backups/eta-20261110T2030Z.dump.age --key /backups/restore-key.txt
   ```
   - Success prints `Restored ...`.
   - Failure prints `Restore failed, the database is unchanged`. The database is then exactly as it was before. Tell the developer.
5. **Delete** `backups/restore-key.txt`.
6. **Update the database layout** to this version:
   ```
   docker compose run --rm --no-deps migrate
   ```
7. **Pause the bot** for checking:
   ```
   docker compose run --rm --no-deps migrate python -m app.tools.restore mark
   ```
   It prints `RESTORED blocker opened. Automated replies are stopped.`
8. **Start everything**:
   ```
   docker compose up -d
   ```
9. **Staff checklist** (in the dashboard and Business Suite) before automation resumes:
   - **Sends:** replies that were in flight during the backup now show as uncertain, and their conversations appear in the **Human queue**. For each one, check in Business Suite whether the customer got the reply.
   - **Handoffs:** check that every conversation that needs a person is in the Human queue and has the **Human Needed** label.
   - **Labels:** on **Settings**, check the label status, and press **Sync labels** if anything failed.
   - **Spend:** on **Spend**, compare the spend with the AI Gateway total.
   - **Messages since the backup:** anything customers sent after the backup time is not in the bot. Answer those in Business Suite.
10. An administrator resolves **RESTORED** on the **Spend** page. Automated replies start again.

---

## 7. Upgrade to a new version

The developer gives you two things: the new version as a file (`eta.bundle`), and its release name (for example `release-20261110-1`).

1. Bring in the new version (use the real path of the file):
   ```
   git fetch /path/to/eta.bundle "refs/tags/*:refs/tags/*"
   ```
2. Run the upgrade. It backs up first, switches version, rebuilds, and checks that everything answers. If a check fails, it switches back to the old version by itself.
   - **macOS:**
     ```
     scripts/upgrade.sh release-20261110-1
     ```
   - **Windows:**
     ```
     powershell -ExecutionPolicy Bypass -File scripts\upgrade.ps1 release-20261110-1
     ```
3. It should end with `4/4 Upgrade to release-20261110-1 done.`
   - If it prints `Rolled back`, the old version is running again. Tell the developer.
   - If it says the rollback also failed, follow section 6 with the backup it made in step 1/4 (the newest file ending in `-pre-upgrade.dump.age`), and tell the developer.
4. Open the dashboard and check the health strip.

---

## 8. After a power cut, an internet outage, or a restart

While the computer or internet is down, the bot receives nothing. Staff should answer customers directly in **Business Suite**.

When it is back:

1. Wait 5 minutes for Docker Desktop to start everything. Then check that every part runs:
   ```
   docker compose ps
   ```
   Each service listed should say `running`. (`migrate` runs once at start and is not listed afterwards; that is normal.) If something is missing, run `docker compose up -d`.
2. Open the dashboard **Overview** and read the health strip:
   - **Last webhook event** should become recent once a customer writes.
   - **Heartbeats** for the workers and `beat` should be under 2 minutes old.
   - **Oldest job** should be empty or a few seconds.
   - **Label backlog** and **unconfirmed sends** should fall to zero within a few minutes.
3. Look at the **Human queue**. Replies that may or may not have reached customers appear there. Check them in Business Suite.
4. Answer in Business Suite any customer who wrote during the outage. Meta does not always resend those messages, and the bot never replies to old messages by itself.
5. If an alert banner stays for more than 10 minutes, see section 9, then tell the developer.

---

## 9. Alerts

Alerts appear on the dashboard and in Telegram. Each Telegram message has a title, what it means, and what to do. A message is sent when an alert starts, as a reminder every 30 minutes while it lasts, and once (✅ Fixed) when it clears.

An admin can change two numbers on **Settings**, in **Alert timing**: how many minutes without a Facebook message before staff are told (30 by default), and how often the reminders come (30 by default). The check for Facebook messages runs only in the **Active hours** next to it.

The table below uses the names the dashboard and Telegram show as titles in the first column.

| Alert | What it means | What to do |
| --- | --- | --- |
| Facebook messages stopped arriving (`webhook_silent`) | No message from Facebook for 30 minutes (the setting) during active hours. | Check the internet and that `cloudflared` and `webhook` are running (`docker compose ps`). Send a test message to the Page. |
| A background worker stopped (`worker_down`) | A worker stopped. Replies are not processed. | `docker compose up -d`. If it repeats, tell the developer. |
| The scheduler stopped (`beat_down`) | The scheduler stopped. Checks and backups do not run. | `docker compose up -d`. If it repeats, tell the developer. |
| The Facebook browser stopped (`fbweb_down`) | The bridge for a Facebook Page answered by browser has not reported for 2 minutes. That Page gets no automatic replies. | Start the bridge again on the computer with Chrome (section 2, Facebook by browser). Check the Chrome window is open and logged in. |
| Replies are stuck in the queue (`queue_stuck`) | Replies are waiting too long. | `docker compose up -d`, including `redis`. Then check the health strip. |
| Automatic replies are switched off (`blocker_active`) | Automated replies are stopped (budget, a staff pause, a Meta token or permission problem, a Telegram account that turned the bot off or a wrong customer bot token, or a restore). | Open **Spend**. It explains the reason and how to resume. |
| Replies are failing to send (`send_failures`) | Many replies failed in 15 minutes. | Check the Meta Page and app status. Tell the developer. |
| Page labels cannot be set (`label_permission`) | Labels cannot be set on Meta. | An administrator checks the Page permissions, then presses **Sync labels** in **Settings**. |
| The AI budget is almost used up (`budget_near_cap`) | The AI budget is nearly used up. | An administrator decides whether to raise the cap on **Spend**. |
| The backup is out of date (`backup_failed`) | No backup for over 26 hours. | Make a backup now (section 5). If it fails, tell the developer. |
| Replies are waiting for review (`review_backlog`) | Replies have waited more than a day for review. | Ask staff to work through the **Review queue**. |
| `database_down` | The dashboard cannot reach the database. | Check Docker Desktop is running, then `docker compose up -d`. Tell the developer. |

If the computer, Docker, or the internet is down, nothing can send an alert. Staff notice because Business Suite messages go unanswered.

---

## 10. Changing passwords and keys

Change a secret when someone who knew it leaves, when it may have leaked, or when Meta or a provider asks you to. Most secrets live in `.env`. The database and Redis passwords live in `secrets/`. After changing `.env`, run `docker compose up -d`, which restarts the parts that use it.

| Secret | Steps |
| --- | --- |
| A Page's access token | Create the new token in Meta. Open the Page on **Pages** and use **Replace the token**. No restart is needed. If **Spend** shows a Meta token blocker for that Page, an administrator resolves it there. |
| Page token key (`secrets/page_token_key.txt`) | Changing it makes every saved Page token unreadable. Only change it if it leaked: make a new one (section 4, step 2), run `docker compose up -d --force-recreate`, then paste each Page's token again on **Pages**. Keep the new key with the backup key. |
| Meta app secret (`META_APP_SECRET`) | Reset it in the Meta app, then **immediately** put it in `.env` and run `docker compose up -d`. Meta signs messages with the new secret at once; messages in the gap are refused and Meta sends them again. |
| Webhook verify token (`META_VERIFY_TOKEN`) | Put a new random value in `.env`, run `docker compose up -d`, then verify the webhook again in the Meta app with the new value. |
| AI Gateway keys (`AI_GATEWAY_KEY_LIVE`, `AI_GATEWAY_KEY_EVAL`) | Create the new key with **the same budget limit** first. Put it in `.env`, run `docker compose up -d`, then revoke the old key. |
| Telegram bot token (`TELEGRAM_BOT_TOKEN`) | In Telegram, ask @BotFather to revoke and issue a new token. Put it in `.env`, run `docker compose up -d`. |
| Telegram customer bot token (`secrets/telegram_customer_bot_token.txt`) | In @BotFather, `/revoke` the customer bot's token and copy the new one into the file. Run `docker compose up -d --force-recreate`, then the `set-webhook` command of section 2 (Add a Telegram account). Connected accounts stay connected. |
| Telegram webhook secret (`secrets/telegram_webhook_secret.txt`) | Put 64 new random letters and digits in the file (no line break at the end). Run `docker compose up -d --force-recreate`, then the `set-webhook` command of section 2 at once: until then, Telegram's messages are refused and Telegram sends them again. |
| Browser bridge secret (`secrets/fbweb_secret.txt`) | Put 64 new random letters and digits in the file. Run `docker compose up -d --force-recreate`, copy the file to the computer with Chrome if it is another one, and start the bridge again. |
| Database password (`secrets/pg_password.txt`) | Run `docker compose exec postgres psql -U eta -c "\password eta"` and type the new password twice. Put the same password in `secrets/pg_password.txt` (no line break at the end). Run `docker compose up -d --force-recreate`. |
| Redis password (`secrets/redis_password.txt`) | Put the new password in the file (no line break at the end). Run `docker compose up -d --force-recreate`. Nothing is lost. |
| Tunnel token (`secrets/tunnel_token.txt`) | In Cloudflare, **Zero Trust → Networks → Tunnels**, open the tunnel and make a new token (or refresh it). Replace the file's content. Run `docker compose up -d --force-recreate cloudflared`. |
| Backup key | Make a new key pair (section 4, step 3) and put the new public key in `.env`. **Keep the old private key** for as long as old backups exist (about 2 months). |
| Staff dashboard passwords | Each person changes their own. Administrators manage users on the **Users** page. |

**Money questions.** By default, only messages about putting money in or taking money out go to staff. To send *every* message that mentions money to staff, set `MONEY_MENTIONS_TO_STAFF=true` in `.env` and run `docker compose up -d`. Note: the ad's opening question mentions money, so with this on, every new customer goes to staff.

---

## 11. Releases (for the developer)

- `make release` runs the full local CI, then tags `release-<YYYYMMDD>-<n>` on a clean `main`.
- Give the operator `git bundle create eta.bundle --all` and the tag name, then section 7 applies.
- Migrations stay compatible with the previous release, so a rollback to the previous tag works without undoing the database.

---

## 12. Oracle cloud server (optional)

Use this instead of a computer at the office. The bot runs on an Oracle Cloud server (design §30). Staff open the dashboard with a web address and an email code.

### 12.1 Once, in Cloudflare

1. Zero Trust > Networks > Tunnels > the tunnel > Public hostnames > Add. Hostname: the dashboard address (for example `support-test.etabets.com`). Service: `HTTP`, `caddy:80`.
2. Zero Trust > Access > Applications > Add > Self-hosted. Use the same address. Add a policy: Allow, Emails, and list each staff email. Login method: One-time PIN.

### 12.2 Once, on the server

1. Copy `.env` to `~/eta-support/.env` on the server. In it, set `DASHBOARD_HOST` to the dashboard address, remove `LAN_IP`, and add this line:
   `COMPOSE_FILE=docker-compose.yml:docker-compose.oracle.yml`
2. Copy `secrets/tunnel_token.txt` to `~/eta-support/secrets/tunnel_token.txt`.
3. **Stop the bot on any other computer that uses the same tunnel.** Two copies would share the messages.

### 12.3 Deploy or upgrade (from the developer's Mac)

```
scripts/oracle-deploy.sh ubuntu@<server address>
```

It sends only the saved code, builds it on the server, and starts it. The first time, also do steps 6, 10 and 11 of section 4 (first administrator, first messages, AI price) on the server, inside `~/eta-support`.

### 12.4 Good to know

- Backups are made every night in `~/eta-support/backups` on the server. Copy them somewhere else from time to time.
- Use a Pay As You Go Oracle account, so Oracle does not take back a quiet free server. The free allowance stays free.
