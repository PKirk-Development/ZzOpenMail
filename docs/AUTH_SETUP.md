# Gmail access setup, in plain words

ZzMail needs permission to sort your mail. Google gives it that permission as a **token**. Think of a token as a library card: ZzMail shows it to Google to prove it is allowed into your mailbox.

Tokens made while your Google app is in **Testing** mode expire after 7 days. That is the most common reason ZzMail suddenly stops working on an account. This guide shows how to publish the app so the cards last, make a card for each account, and give the cards to GitHub.

Google renames buttons now and then, so yours may be worded a little differently. The steps stay the same.

## Before you start

You need about 20 minutes and:

- A computer with Python 3.10 or newer. Check by typing `python3 --version` in a terminal (on Windows, `python --version`).
- Admin access to your private copy of this repository on GitHub.
- The sign-in for each Gmail account you want ZzMail to sort.
- This repository's files on that computer. Download it as a ZIP from GitHub and unzip it, or clone it.

## 1. Publish the app (do this first)

If you make new tokens before publishing, they will expire in 7 days again.

1. Go to console.cloud.google.com and sign in. Choose your ZzMail project from the project menu at the top.
2. In the left menu, open **Google Auth Platform**, then **Audience**. On older versions, go to **APIs & Services, OAuth consent screen**.
3. Find "Publishing status". If it says **Testing**, click **Publish app**, then **Confirm**.
4. It should now say **In production**. If Google offers to submit the app for verification, you can skip it. Verification is only needed for apps used by the public.

The user type should be **External**. That is correct for personal `@gmail.com` accounts.

## 2. Get your key file

1. In the same project, open **Clients** (or **APIs & Services, Credentials**).
2. Click your OAuth client. It should be the "Desktop app" type.
3. Click **Download JSON** and save it as `client_secret.json` somewhere you can find it, outside the repository folder.
4. If Google will not let you download it again, add a new secret to the client or create a new Desktop app client, then download that file. Each token carries its own key inside it, so tokens you made earlier are not affected.

Never commit `client_secret.json`. The `.gitignore` already excludes it.

## 3. Make a token for each account

Do this once per Gmail account, one account at a time.

1. Open a terminal and go into the ZzMail folder.
2. First time only:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Run the setup helper with the real path to your key file:
   ```bash
   python3 auth_setup.py --credentials /path/to/client_secret.json
   ```
4. A web page opens. **Choose the account you are making the token for.** Picking the wrong one is the easiest mistake.
5. Google says it has not verified the app. That is normal for your own app. Click **Advanced**, then **Go to (your app name) (unsafe)**.
6. Click **Continue** or **Allow**. The wording is close to "view and modify but not delete your email". ZzMail never sends or deletes mail.
7. Go back to the terminal. Copy the single long line between `--- TOKEN JSON (copy this) ---` and `--- END TOKEN JSON ---`.
8. Treat that line like a password. Do not paste it into chats, issues, documents, or commits. Go straight to the next section.

## 4. Give the token to GitHub

1. In your repository, open **Settings, Secrets and variables, Actions**.
2. Create or edit the secret for this account: `GMAIL_ACCOUNT_1` for the first, `GMAIL_ACCOUNT_2` for the second, and so on. Number them in order with no gaps.
3. Set the value to the email address, one colon, then the token line, with no spaces or line breaks:
   ```
   you@gmail.com:{"token": "...", ...}
   ```
4. Click **Update secret** (or **Add secret**).
5. Repeat sections 3 and 4 for each remaining account.

## 5. Test it

1. Go to **Actions, ZzMail Filter, Run workflow**, tick **Dry run**, and run it.
2. Open the finished run. Every account should show "Processing" with no `Failed to process`.
3. The dry run lists what ZzMail would change, using message IDs only. If it looks right, run it again with Dry run unticked, or wait for the next scheduled run.

## What can still break a token

After the app is published, a token should only die if you do something to it:

- Changing the account's password. Redo sections 3 and 4 for that account.
- Removing ZzMail from the account's third-party access page.
- Running `auth_setup.py` more than about 100 times for one account and one client. Google keeps only the newest 100.
- Deleting the OAuth client or the Cloud project.
- Not using the token for about 6 months. Scheduled runs prevent this.

When a token does die, the run turns red and the error names the account and the secret to replace, for example `Gmail access for you@gmail.com has expired or was revoked ... update the GMAIL_ACCOUNT_1 secret`. Fixing it takes about two minutes.

## If something goes wrong

| What you see | What it means |
|---|---|
| "Access blocked" or "app not verified" with no Advanced button | Check that the app is **In production** and the user type is **External**. |
| The browser never opens | Run the command on a computer with a screen, not over a remote connection. |
| `invalid_grant` again right away | The token was made for the wrong account, or the email in the secret does not match it. Redo that account. |
| `No accounts configured` | The secret is empty, has no colon, or its number skips a slot. |

Google can change how this works over time. If a step no longer matches what you see, the "OAuth 2.0 for Google" pages on Google's developer site have the current details.
