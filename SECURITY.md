# Security Policy

ZzMail handles OAuth refresh tokens for Gmail accounts, so please treat security reports seriously.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's private vulnerability reporting instead: open the **Security** tab of this repository and choose **Report a vulnerability**. Include what you found, how to reproduce it, and the impact you think it has.

## Guidance for people running ZzMail

- Run it from a **private** repository. `state.json` lists the email addresses of your contacts and blocked senders, and the repository's Actions secrets hold mailbox access tokens.
- Never commit `client_secret*.json`, `token*.json`, or `.env` files. The `.gitignore` already excludes them.
- Only give write access to people you trust with your mailbox. Anyone who can edit the workflow can read the secrets it uses.
- If a token may have leaked, revoke ZzMail's access at https://myaccount.google.com/permissions, delete the GitHub secret, and run `auth_setup.py` again.
- Review every pull request that touches `.github/workflows/` or `filter.py` before merging.

## Scope of access

ZzMail requests only the `gmail.modify` scope. It reads message headers and snippets, adds labels, removes the `INBOX` and `UNREAD` labels, and never sends or permanently deletes mail.
