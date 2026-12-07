# ZzMail

ZzMail is a free, self hosted Gmail inbox organizer. It runs on a schedule in GitHub Actions, looks at unread mail in one or more Gmail accounts, and sorts the low priority stuff into `Zz.` labels. Mail from people you actually write to stays in your inbox.

There is no server to host and nothing to pay for. The only stored data is one small JSON file that the job commits back to your repository.

ZzMail is released into the public domain. Use it, change it, and build on it however you like.

## Contents

1. [What it does](#what-it-does)
2. [Quick start](#quick-start)
3. [Using it day to day](#using-it-day-to-day)
4. [How it works](#how-it-works)
5. [Configuration](#configuration)
6. [Security and privacy](#security-and-privacy)
7. [Troubleshooting](#troubleshooting)
8. [Known limitations](#known-limitations)
9. [Contributing](#contributing)
10. [License](#license)

## What it does

On every run, for every configured account, ZzMail:

- Learns your real contacts: anyone you have both emailed and received email from.
- Leaves mail from those contacts alone.
- Labels everything else as news, finance, or later.
- Archives mail from senders you have blocked.
- Marks unread spam as read.

It learns from how you move mail around in Gmail, so there is nothing to configure for normal use.

ZzMail never sends mail, never permanently deletes mail, and never reads full message bodies. It only adds labels, removes `INBOX` (archiving), and removes `UNREAD` from spam.

| Label | Meaning |
|-------|---------|
| `Zz. Later` | Unknown senders and anything that did not match another rule. |
| `Zz. News` | Newsletters, promotions, and other bulk mail. |
| `Zz. Finances` | Receipts, invoices, order confirmations, and billing mail. |
| `Zz. Vaporize` | Senders you never want to see. Their mail is labeled and archived automatically. |

## Quick start

You need a Gmail account, a GitHub account, and Python 3.10 or newer on your own computer for one setup step.

### 1. Create your own private copy

Click **Use this template** (or **Fork**) on GitHub and create the repository as **private**. Keep it private: it will store your contact list and your mailbox access tokens (see [Security and privacy](#security-and-privacy)).

If you forked a public repository, note that GitHub does not allow a fork of a public repository to be made private. Use **Use this template**, or create a new private repository and push the code to it.

### 2. Enable the Gmail API

Do this once for all of your accounts.

1. Open the [Google Cloud Console](https://console.cloud.google.com/) and create a project.
2. Enable the **Gmail API** for the project.
3. Configure the **OAuth consent screen**. Add each Gmail address you plan to use as a test user. Apps left in "Testing" status get refresh tokens that expire after 7 days, so move the app to "In production" (**Publish app**) before you make any tokens if you want them to last. For personal use you can leave it unverified and accept Google's warning screen for your own accounts.
4. Go to **APIs & Services, Credentials, Create Credentials, OAuth client ID**, choose **Desktop app**, and download the JSON file as `client_secret.json`.

Keep `client_secret.json` outside the repository folder, or rely on `.gitignore`, which already excludes it.

### 3. Generate a token for each account

New to this? [docs/AUTH_SETUP.md](docs/AUTH_SETUP.md) walks through publishing the app, making tokens, and updating the secrets in plain language.

On your own computer, from a clone of your repository:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python auth_setup.py --credentials /path/to/client_secret.json
```

A browser opens. Sign in with the Gmail account you want to organize and approve access. The script prints a token block:

```
--- TOKEN JSON (copy this) ---
{"token": "...", "refresh_token": "...", ...}
--- END TOKEN JSON ---
```

Repeat for each account, signing in with a different one each time. Treat the printed token like a password. Do not paste it into chat, issues, or commits.

### 4. Add the GitHub secrets

In your repository go to **Settings, Secrets and variables, Actions, New repository secret**. Create one secret per account, numbered from 1 with no gaps:

```
Name:  GMAIL_ACCOUNT_1
Value: you@gmail.com:{"token": "...", "refresh_token": "...", ...}
```

The value is the email address, one colon, then the full token JSON exactly as printed. The workflow supports up to five accounts (`GMAIL_ACCOUNT_1` to `GMAIL_ACCOUNT_5`). If you number them with a gap, everything after the gap is ignored.

### 5. Allow the workflow to commit

Go to **Settings, Actions, General, Workflow permissions**. Make sure Actions are enabled. The workflow requests `contents: write` itself, so the default read only setting is fine as long as the workflow file is unchanged. If your organization restricts this, grant read and write permission.

### 6. Run it

Open **Actions, ZzMail Filter, Run workflow**. A healthy first run for a new account logs `Onboarding: starting first-time setup` and then `Onboarding complete`. After that the workflow runs by itself at the top of every hour (UTC).

The first run sorts your entire inbox, read and unread, so expect a lot of mail to move. Try it on a throwaway account first if you are nervous.

## Using it day to day

You teach ZzMail by moving mail in Gmail.

- **Block a sender:** move one of their messages into `Zz. Vaporize`. On the next run that sender is blocked and all of their future mail is archived under that label.
- **Rescue a sender:** move one of their messages from a `Zz.` label back into your inbox. On the next run they are whitelisted and unblocked.
- **Run right now:** use **Run workflow** in the Actions tab.
- **Preview without changing anything:** see [Dry run](#dry-run).
- **Edit the lists by hand:** change `state.json` and commit. Keep the JSON valid.
- **Pause everything:** disable the workflow in the Actions tab.
- **Re-run onboarding for an account:** set its `onboarded` value to `false` in `state.json`. This sorts the whole inbox again, so do it deliberately.

## Dry run

A dry run reads your mailbox and logs what ZzMail would do, but changes nothing. It never creates labels, labels or archives mail, marks spam read, or saves `state.json`. Use it before the first real run, after editing the sorting rules, or whenever you are curious.

**In GitHub Actions:** open **Actions, ZzMail Filter, Run workflow**, tick **Dry run**, and run it. Read the log for lines starting with `[DRY RUN]`. The last line reports how many message changes would have been made. The hourly schedule is never a dry run.

**On your own computer:**

```bash
python filter.py --dry-run
# or
ZZMAIL_DRY_RUN=1 python filter.py
```

Without a `GITHUB_TOKEN`, a local dry run reads `state.json` from disk instead of GitHub. You still need `GMAIL_ACCOUNT_1` and friends set.

Things to know:

- Logs list message IDs and label changes only, never senders or subjects, because Actions logs on a public repository are public.
- A dry run simulates the whitelist and blocklist in memory for that run only. Because no labels are really applied, it cannot show what a second run would do after your changes.
- On a brand new account, a dry run lists every inbox message that onboarding would move.

## How it works

Each run loads `state.json` and processes every account. If anything changed, it saves `state.json` back as a commit by the `ZzMail` bot. Runs that change nothing make no commit. Gmail is accessed through the official Gmail API using the refresh tokens in your secrets. State is read and written through the GitHub contents API with the workflow's built in `GITHUB_TOKEN`.

| File | Purpose |
|------|---------|
| `filter.py` | The whole application. |
| `docs/AUTH_SETUP.md` | Plain language guide to publishing the Google app, making tokens, and replacing expired ones. |
| `auth_setup.py` | One time local helper that runs the Google sign in and prints a token. |
| `tests/` | Unit tests that run against a fake in-memory Gmail service. No network or real account needed. |
| `state.json` | Per account whitelist, blocklist, onboarding flag, and time of the last scan. Written by the bot. |
| `requirements.txt` | Python dependencies. |
| `.github/workflows/run.yml` | The hourly workflow. |

**Sorting rules.** Each candidate message is checked in order, and the first match wins.

| Order | Condition | Result |
|-------|-----------|--------|
| 1 | Sender is on the blocklist | Add `Zz. Vaporize` and archive |
| 2 | Sender is on the whitelist | Leave it alone |
| 3 | Subject or snippet matches `receipt\|order confirmation\|invoice\|your purchase\|transaction\|billing` | Add `Zz. Finances` and archive |
| 4 | Has a `List-Unsubscribe` header, `Precedence: bulk`, or "unsubscribe" in the snippet | Add `Zz. News` and archive |
| 5 | Anything else | Add `Zz. Later` and archive |

The sender is the lowercased address from the `From` header. Ongoing runs only look at unread inbox mail. Onboarding looks at the whole inbox.

**Onboarding (first run per account):** create labels, seed the whitelist from 90 days of two way contacts, import existing `Zz. Vaporize` senders as blocks, sort the whole inbox, archive already labeled inbox mail, mark spam read.

**Ongoing (every later run):** add new two way contacts to the whitelist (using mail since the previous run, tracked by `last_scan` in `state.json`, with a 10 minute overlap; any address seen on only one side gets one quick search for the other side over the last 90 days, so a letter you sent on Monday and a reply on Thursday still count as a friendship), detect manual rescues, import new `Zz. Vaporize` senders, mark spam read, sort unread inbox mail.

**State file format:**

```json
{
  "accounts": {
    "you@gmail.com": {
      "onboarded": true,
      "last_scan": 1800000000,
      "whitelist": ["friend@example.com"],
      "blocklist": ["spammer@example.com"]
    }
  }
}
```

## Configuration

There are no config files. Behavior is set by constants at the top of `filter.py`:

| Constant | Default | Meaning |
|----------|---------|---------|
| `SCOPES` | `gmail.modify` | OAuth scope. Must match `auth_setup.py`. |
| `LABELS` | the four `Zz.` labels | Labels created and used. |
| `RECEIPT_RE` | see sorting rules | Pattern for the finance rule. |
| `ONBOARDING_HISTORY_DAYS` | `90` | Lookback for the first whitelist seed. |
| `FALLBACK_LOOKBACK_HOURS` | `24` | Lookback for an account that has no `last_scan` yet. |
| `LAST_SCAN_MAX_AGE_SECONDS` | `21600` | Save `state.json` anyway if the stored `last_scan` is older than this, even when nothing else changed. |
| `SCAN_OVERLAP_SECONDS` | `600` | How far before the last run to re-check, in case Gmail indexed mail late. |
| `HTTP_TIMEOUT_SECONDS` | `30` | Timeout for GitHub API calls. |
| `ZZMAIL_DRY_RUN` (env) | unset | Set to `1` for a dry run. Same as `--dry-run`. |

If you rename a label, also update the label names used directly inside `_triage`.

To use a different schedule, edit the `cron` line in `.github/workflows/run.yml`. To use more than five accounts, add more `GMAIL_ACCOUNT_N` lines to the workflow's `env` block.

## Security and privacy

- **Keep your repository private.** `state.json` lists the addresses of your contacts and blocked senders, and your Actions secrets give access to your mailboxes. This repository ships with an empty `state.json` on purpose.
- **Limited Gmail scope.** ZzMail uses `gmail.modify`. It cannot send mail or permanently delete it.
- **Secrets stay in GitHub.** Tokens live only in encrypted Actions secrets. They are never written to the repository or printed by the script. Anyone who can edit the workflow can read them, so limit write access and review pull requests that change `.github/workflows/` or `filter.py`.
- **Local files are ignored by git.** `.gitignore` excludes `client_secret*.json`, `token*.json`, and `.env`.
- **Workflow hardening.** The workflow uses least privilege permissions, a concurrency group so runs never overlap, a timeout, and does not persist checkout credentials. Consider pinning the actions to commit SHAs if you want stricter supply chain protection.
- **Revoking access.** Delete the secret, then remove the app at [Google Account permissions](https://myaccount.google.com/permissions). Disable the workflow to stop all runs.

See [SECURITY.md](SECURITY.md) for how to report a vulnerability.

## Troubleshooting

| Symptom | Likely cause and fix |
|---------|----------------------|
| `No accounts configured` | `GMAIL_ACCOUNT_1` is missing or empty. Check the secret name. |
| An account is never processed | Gap in the secret numbering, or the value has no colon. |
| Run fails with `Failed to process <email>` | That account errored, usually a bad or expired token. The other accounts still ran and state was saved, and the run is marked failed so you get notified. |
| `Gmail access for <email> has expired or was revoked` (also shown as a red annotation on the run, with `invalid_grant` in the log) | That account's saved token no longer works. This happens after 7 days for OAuth apps in Testing status, or after you revoke access or change the password. The message names the secret to replace. Publish the OAuth app first, rerun `auth_setup.py` for that account, and update the secret. Step by step: [docs/AUTH_SETUP.md](docs/AUTH_SETUP.md). |
| `403` when saving state | The workflow lacks `contents: write`, or branch protection blocks the bot commit. |
| `409` or `422` when saving state | `state.json` changed during the run, for example from a manual edit. Rerun. |
| Labels appear twice | A label was renamed. Names must match exactly, including the space after the period. |
| Quota errors on a huge mailbox | Rerun. Onboarding only counts as complete after it finishes. |

## Known limitations

These are open invitations to improve things.

- **Lists only grow.** Nothing ages out of the whitelist or blocklist automatically.
- **Exact address matching.** Two addresses from the same company are separate senders.
- **Snippet based keywords.** Only Gmail's short preview is checked.
- **500 message cap per query.** A huge backlog may take several runs.
- **Quiet runs are not committed.** `state.json` is only committed when a list, flag, or account changed, or when the saved `last_scan` is more than 6 hours old. A run that sorts mail but learns no new contacts leaves your history alone.

## Running the tests

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -t . -v
```

The tests use a small fake Gmail service in `tests/fake_gmail.py`, so they never touch a real mailbox. GitHub runs them on every push and pull request.

## Contributing

Contributions of every size are welcome: bug fixes, tests, docs, new sorting rules, or whole new ideas. Start with [CONTRIBUTING.md](CONTRIBUTING.md), which lists good first tasks such as a dry run mode, unit tests with a mocked Gmail service, and configurable labels. Open an issue to talk through a bigger idea first, or just send a pull request.

Please never post tokens, client secrets, or real contact lists in issues or pull requests.

## License

ZzMail is dedicated to the public domain under [The Unlicense](LICENSE). You can copy, modify, publish, sell, and distribute it for any purpose, with no conditions and no attribution required.
