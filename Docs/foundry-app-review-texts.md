# Foundry Academy: App Review texts

Ready-to-paste texts for Meta's App Review of the **Foundry Academy** app (the test run before ETA's own app). They follow `meta-verification-guide.md` Part 8, with ETA replaced by Foundry Academy. Fill in the three `[...]` places first.

- `[Page link]`: the Foundry Academy Page's address, for example `https://www.facebook.com/...`
- `[legal name]`: Foundry Academy's legal business name, as in business verification.
- `[server country]`: the country of the Oracle Cloud region the bot runs in.

## 1. Permissions to request

In **App Review → Permissions and features**, click **Request advanced access** for each:

`pages_messaging`, `pages_manage_metadata`, `pages_read_engagement`, `pages_show_list`, `business_management`, **Business Asset User Profile Access**.

## 2. Data handling answers

| Question (roughly) | Answer |
| --- | --- |
| Do you share Meta data with data processors or service providers? | **Yes.** Oracle Cloud hosts our server, where the messages are stored. Vercel AI Gateway passes the customer's message text, with names, phone numbers, bank details and links removed, to an AI model that only picks one of our ready-made replies. Cloudflare carries the messages securely from Meta to our server. Nothing else is shared. |
| Which countries do they work from? | Oracle, Vercel and Cloudflare are United States companies. Our server is in `[server country]`. |
| Who is responsible for the data? | `[legal name]` |
| Requests from public authorities in the last year? | **No** (unless Foundry Academy has had one). |

## 3. Reviewer instructions

"Do reviewers need to log in to use your app?": **No**. Then paste:

> Our app answers customer messages on our Facebook Page with ready-made replies, and silently passes other chats to our staff.
> 1. Open Messenger and send a message to our Page "Foundry Academy": [Page link].
> 2. Send "hii". The app answers within a few seconds with a reply that starts with your first name, and shows three buttons.
> 3. Tap any button, for example "Courses". The app sends the matching answer.
> 4. Open the menu and tap "Talk to a person", or send "I want to talk to a person". The app does not reply. Our staff see the chat with the label "Human Needed" in Meta Business Suite and answer it there.
>
> The screen recordings show the same steps and the Page connection.

## 4. One description per item

Paste each description into its own item and upload the matching video.

| Item | Video | Description to paste |
| --- | --- | --- |
| `pages_messaging` | B | Foundry Academy uses this permission to reply to people who message our own Facebook Page. When someone asks a common question, such as which courses we offer or how to join, our system sends one of our ready-made replies within seconds and can offer reply buttons. Replies are only sent within 24 hours of the person's last message. Questions the system cannot answer go to our staff, who reply from Meta Business Suite. The screen recording shows a test customer messaging the Page and receiving an answer. |
| `pages_manage_metadata` | A and C | Foundry Academy uses this permission for two things on our own Page. First, to subscribe our app to the Page's webhook, so customer messages reach our system. Second, to add and remove our contact labels, such as "Human Needed", so staff can find chats that need a person in the Meta Business Suite inbox. The screen recordings show the Page being connected and the label appearing on a chat. |
| `pages_read_engagement` | A | Foundry Academy uses this permission to read basic details of our own Page, such as the Page name and ID, when our admin connects the Page to our customer care system. It is required together with our other Page permissions. The screen recording shows our admin connecting the Page. |
| `pages_show_list` | A | Foundry Academy uses this permission to show the list of Facebook Pages our admin manages, so the admin can choose which Page to connect to our customer care system. The screen recording shows the list of Pages and the admin choosing ours. |
| `business_management` | A | Meta requires this permission together with pages_messaging and pages_show_list. Our Page and this app both belong to Foundry Academy's business portfolio. The app uses this permission only to access the Pages that belong to our business. The screen recording shows our admin connecting the Page from our business. |
| **Business Asset User Profile Access** | B | Foundry Academy uses this feature to read only the first name of a person who has messaged our Page, so a reply can greet them by name, for example "Hi Nimal!". The name is kept on our own server, is never sent to any other service, and the person's data can be deleted on request. The screen recording shows a reply that starts with the test customer's first name. |

## 5. Submit

Click **Submit for review** and agree to Meta's Platform Onboarding Terms. Keep the bot running until Meta answers.
