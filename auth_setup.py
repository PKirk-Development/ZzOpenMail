"""
ZzMail one-time OAuth setup — run locally once per Gmail account.
Produces a token JSON string to store as a GitHub Actions secret.

Usage:
    python auth_setup.py --credentials /path/to/client_secret.json

Then copy the printed token JSON and add it as a GitHub Actions secret:
    GMAIL_ACCOUNT_1=you@gmail.com:<token_json>
"""

import argparse
import json
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


def main():
    parser = argparse.ArgumentParser(description="ZzMail OAuth setup")
    parser.add_argument("--credentials", required=True, help="Path to client_secret.json from Google Cloud Console")
    args = parser.parse_args()

    flow = InstalledAppFlow.from_client_secrets_file(args.credentials, SCOPES)
    creds = flow.run_local_server(port=0)

    token_data = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": list(creds.scopes),
    }

    token_json = json.dumps(token_data)
    print("\n--- TOKEN JSON (copy this) ---")
    print(token_json)
    print("--- END TOKEN JSON ---\n")
    print("Add this as a GitHub Actions secret named GMAIL_ACCOUNT_N where N is 1, 2, 3...")
    print("Format: your@gmail.com:<token_json>")


if __name__ == "__main__":
    main()
