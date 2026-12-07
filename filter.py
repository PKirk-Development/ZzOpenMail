"""
ZzMail - Gmail inbox organizer

Two-phase design per account:
  Onboarding (first run): create labels, full 90-day whitelist seed, bulk triage all unread
  Ongoing (every run):    incremental sent scan (last 2hrs), rescue/vaporize/spam/triage
"""

import argparse
import base64
import copy
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("zzmail")

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

LABELS = ["Zz. Later", "Zz. News", "Zz. Finances", "Zz. Vaporize"]

RECEIPT_RE = re.compile(
    r"receipt|order confirmation|invoice|your purchase|transaction|billing",
    re.IGNORECASE,
)

ONBOARDING_HISTORY_DAYS = 90
# Ongoing runs only look at mail newer than the previous run ("last_scan" in state.json).
# These two settings tune that:
FALLBACK_LOOKBACK_HOURS = 24   # used when an account has no last_scan yet
SCAN_OVERLAP_SECONDS = 600     # re-check this much older mail, in case Gmail indexed it late

# state.json is only committed when something changed. A run that changes nothing
# but the last_scan time does not commit, unless the saved last_scan is this old.
LAST_SCAN_MAX_AGE_SECONDS = 6 * 3600
HTTP_TIMEOUT_SECONDS = 30

# Dry run: read everything, log what would change, modify nothing.
# Enabled by --dry-run or by setting ZZMAIL_DRY_RUN=1.
DRY_RUN = False
_dry_run_changes = 0
LOCAL_STATE_PATH = "state.json"


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# State via GitHub API
# ---------------------------------------------------------------------------

def _gh_headers():
    token = os.environ["GITHUB_TOKEN"]
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}


def _state_url():
    repo = os.environ["GITHUB_REPOSITORY"]
    return f"https://api.github.com/repos/{repo}/contents/state.json"


def load_state() -> dict:
    if DRY_RUN and not os.environ.get("GITHUB_TOKEN"):
        # Local dry run with no GitHub token: read state.json from disk, read only.
        if os.path.exists(LOCAL_STATE_PATH):
            with open(LOCAL_STATE_PATH, encoding="utf-8") as f:
                content = json.load(f)
            content["_sha"] = None
            log.info(f"[DRY RUN] loaded {LOCAL_STATE_PATH} from disk")
            return content
        return {"accounts": {}, "_sha": None}
    resp = requests.get(_state_url(), headers=_gh_headers(), timeout=HTTP_TIMEOUT_SECONDS)
    if resp.status_code == 404:
        log.info("state.json not found - starting fresh")
        return {"accounts": {}, "_sha": None}
    resp.raise_for_status()
    data = resp.json()
    content = json.loads(base64.b64decode(data["content"]).decode())
    content["_sha"] = data["sha"]
    return content


def save_state(state: dict) -> None:
    if DRY_RUN:
        log.info("[DRY RUN] state.json not saved")
        return
    sha = state.pop("_sha", None)
    payload = {
        "message": f"ZzMail: update state {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "content": base64.b64encode(json.dumps(state, indent=2).encode()).decode(),
        "committer": {"name": "ZzMail", "email": "zzmail-bot@users.noreply.github.com"},
    }
    if sha:
        payload["sha"] = sha
    resp = requests.put(_state_url(), headers=_gh_headers(), json=payload, timeout=HTTP_TIMEOUT_SECONDS)
    resp.raise_for_status()
    log.info("state.json saved")


def _without_last_scan(state: dict) -> dict:
    return {
        email: {k: v for k, v in acct.items() if k != "last_scan"}
        for email, acct in state.get("accounts", {}).items()
    }


def state_changed(before: dict, after: dict, now: float | None = None) -> bool:
    """Should state.json be committed?

    Yes when anything other than last_scan changed (lists, onboarded flag, new account).
    Otherwise only when a saved last_scan is missing or older than LAST_SCAN_MAX_AGE_SECONDS,
    so the lookback window stays small without a commit on every run."""
    if _without_last_scan(before) != _without_last_scan(after):
        return True
    now = time.time() if now is None else now
    for email, acct in after.get("accounts", {}).items():
        if not acct.get("last_scan"):
            continue
        old = before.get("accounts", {}).get(email, {}).get("last_scan")
        if not old or now - old >= LAST_SCAN_MAX_AGE_SECONDS:
            return True
    return False


def account_state(state: dict, email: str) -> dict:
    state.setdefault("accounts", {}).setdefault(email, {
        "onboarded": False,
        "last_scan": None,
        "whitelist": [],
        "blocklist": [],
    })
    return state["accounts"][email]


# ---------------------------------------------------------------------------
# Gmail helpers
# ---------------------------------------------------------------------------

def build_service(token_json: str):
    creds = Credentials.from_authorized_user_info(json.loads(token_json), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def ensure_labels(service) -> dict[str, str]:
    """Return {label_name: label_id}, creating any missing labels.
    Always fetches live Gmail state - never creates duplicates."""
    existing = {
        l["name"]: l["id"]
        for l in service.users().labels().list(userId="me").execute().get("labels", [])
    }
    label_ids = {}
    for name in LABELS:
        if name in existing:
            label_ids[name] = existing[name]
        elif DRY_RUN:
            label_ids[name] = f"DRYRUN_{name}"
            log.info(f"[DRY RUN] would create label: {name}")
        else:
            created = service.users().labels().create(
                userId="me",
                body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
            ).execute()
            label_ids[name] = created["id"]
            log.info(f"Created label: {name}")
    return label_ids


def list_messages(service, query: str, max_results: int = 500) -> list[str]:
    ids = []
    page_token = None
    while True:
        kwargs = {"userId": "me", "q": query, "maxResults": min(max_results - len(ids), 100)}
        if page_token:
            kwargs["pageToken"] = page_token
        resp = service.users().messages().list(**kwargs).execute()
        ids.extend(m["id"] for m in resp.get("messages", []))
        page_token = resp.get("nextPageToken")
        if not page_token or len(ids) >= max_results:
            break
    return ids


def get_headers(service, msg_id: str) -> dict[str, str]:
    msg = service.users().messages().get(
        userId="me", id=msg_id, format="metadata",
        metadataHeaders=["From", "To", "Cc", "Bcc", "Subject", "List-Unsubscribe", "Precedence"],
    ).execute()
    headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
    headers["_labels"] = msg.get("labelIds", [])
    headers["_internal_ms"] = int(msg.get("internalDate", 0) or 0)
    return headers


def get_full_message(service, msg_id: str) -> tuple[dict[str, str], str]:
    msg = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
    headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
    headers["_labels"] = msg.get("labelIds", [])
    return headers, msg.get("snippet", "")


def extract_email(raw: str) -> str:
    m = re.search(r"[\w.+\-]+@[\w.\-]+", raw or "")
    return m.group(0).lower() if m else ""


def _modify(service, msg_id: str, body: dict) -> None:
    """The only place that changes a message. Honors dry run.
    Logs message ids only, never senders or subjects, because Actions logs can be public."""
    global _dry_run_changes
    if DRY_RUN:
        _dry_run_changes += 1
        log.info(f"[DRY RUN] would modify message {msg_id}: {body}")
        return
    service.users().messages().modify(userId="me", id=msg_id, body=body).execute()


def apply_label(service, msg_id: str, label_id: str, archive: bool = False) -> None:
    body = {"addLabelIds": [label_id], "removeLabelIds": []}
    if archive:
        body = {"addLabelIds": [label_id], "removeLabelIds": ["INBOX"]}
    _modify(service, msg_id, body)


# ---------------------------------------------------------------------------
# Shared helpers (used by both onboarding and ongoing)
# ---------------------------------------------------------------------------

def _collect_recent(service, after, min_ms: int = 0) -> tuple[set[str], set[str]]:
    """Return (sent_to, recv_from): addresses you wrote to, and addresses that wrote to you,
    since `after`.

    `after` is whatever Gmail's after: operator accepts: a YYYY/MM/DD date or Unix seconds.
    `min_ms` is an optional exact cutoff (message time in milliseconds) checked on our side,
    so a message older than the cutoff is never counted even if Gmail returns it."""
    sent_ids = list_messages(service, f"in:sent after:{after}")
    sent_to: set[str] = set()
    for msg_id in sent_ids:
        try:
            h = get_headers(service, msg_id)
            if h["_internal_ms"] < min_ms:
                continue
            for field in ["to", "cc", "bcc"]:
                for addr in h.get(field, "").split(","):
                    e = extract_email(addr)
                    if e:
                        sent_to.add(e)
        except HttpError:
            pass

    recv_ids = list_messages(service, f"in:anywhere -in:sent after:{after}")
    recv_from: set[str] = set()
    for msg_id in recv_ids:
        try:
            h = get_headers(service, msg_id)
            if h["_internal_ms"] < min_ms:
                continue
            e = extract_email(h.get("from", ""))
            if e:
                recv_from.add(e)
        except HttpError:
            pass

    return sent_to, recv_from


def _collect_bidirectional(service, after, min_ms: int = 0) -> set[str]:
    """Addresses that appear on both sides (sent-to and received-from) since `after`."""
    sent_to, recv_from = _collect_recent(service, after, min_ms)
    return sent_to & recv_from


def _date_ago(days: int) -> str:
    """A YYYY/MM/DD string `days` ago, in the form Gmail's after: operator accepts."""
    return datetime.fromtimestamp(time.time() - days * 86400, timezone.utc).strftime("%Y/%m/%d")


def _exists(service, query: str) -> bool:
    try:
        return bool(list_messages(service, query, max_results=1))
    except HttpError:
        return False


def _complete_half_friendships(service, sent_to: set[str], recv_from: set[str], skip: set[str]) -> set[str]:
    """Find friendships whose two halves fell in different runs.

    An address seen on only one side recently (you wrote to them, or they wrote to you) is
    checked for the other direction over the last ONBOARDING_HISTORY_DAYS days, with one
    small targeted search each. Addresses in `skip` (already whitelisted or blocked) are
    not checked."""
    since = _date_ago(ONBOARDING_HISTORY_DAYS)
    found: set[str] = set()
    for addr in sorted(((sent_to | recv_from) - (sent_to & recv_from)) - skip):
        if addr in sent_to:
            # You wrote to them recently. Did they ever write to you?
            confirmed = _exists(service, f'in:anywhere -in:sent from:"{addr}" after:{since}')
        else:
            # They wrote to you recently. Did you ever write to them?
            confirmed = _exists(
                service, f'in:sent (to:"{addr}" OR cc:"{addr}" OR bcc:"{addr}") after:{since}')
        if confirmed:
            found.add(addr)
    return found


def _scan_vaporize(service, acct: dict) -> None:
    """Add senders found in Zz. Vaporize to the blocklist."""
    ids = list_messages(service, "label:Zz. Vaporize")
    blocklist = set(acct["blocklist"])
    whitelist = set(acct["whitelist"])
    added = 0
    for msg_id in ids:
        try:
            h = get_headers(service, msg_id)
            e = extract_email(h.get("from", ""))
            if e and e not in blocklist:
                blocklist.add(e)
                whitelist.discard(e)
                added += 1
        except HttpError:
            pass
    if added:
        acct["blocklist"] = sorted(blocklist)
        acct["whitelist"] = sorted(whitelist)
        log.info(f"Vaporize scan: added {added} senders to blocklist")


def _triage(service, label_ids: dict, acct: dict, query: str = "in:inbox is:unread") -> None:
    """Apply cascading sort rules to messages matching query."""
    whitelist = set(acct["whitelist"])
    blocklist = set(acct["blocklist"])
    ids = list_messages(service, query)
    counts = {label: 0 for label in LABELS}

    for msg_id in ids:
        try:
            headers, snippet = get_full_message(service, msg_id)
            sender = extract_email(headers.get("from", ""))
            subject = headers.get("subject", "")

            if sender in blocklist:
                apply_label(service, msg_id, label_ids["Zz. Vaporize"], archive=True)
                counts["Zz. Vaporize"] += 1
                continue

            if sender in whitelist:
                continue

            # Every label below also archives the message. This keeps "Zz.-labeled
            # AND in inbox" meaning exactly one thing: the user moved it back.

            if RECEIPT_RE.search(subject) or RECEIPT_RE.search(snippet):
                apply_label(service, msg_id, label_ids["Zz. Finances"], archive=True)
                counts["Zz. Finances"] += 1
                continue

            has_unsub_header = bool(headers.get("list-unsubscribe"))
            has_bulk = headers.get("precedence", "").lower() == "bulk"
            has_unsub_body = "unsubscribe" in snippet.lower()
            if has_unsub_header or has_bulk or has_unsub_body:
                apply_label(service, msg_id, label_ids["Zz. News"], archive=True)
                counts["Zz. News"] += 1
                continue

            apply_label(service, msg_id, label_ids["Zz. Later"], archive=True)
            counts["Zz. Later"] += 1

        except HttpError as e:
            log.warning(f"Skipping message {msg_id}: {e}")

    log.info(f"Triage complete: {counts}")


def _detect_manual_rescues(service, label_ids: dict, acct: dict) -> None:
    """If a message is in inbox AND has a Zz.* label, user moved it back manually - whitelist sender."""
    whitelist = set(acct["whitelist"])
    blocklist = set(acct["blocklist"])
    rescued = 0
    zz_label_ids = set(label_ids.values())
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y/%m/%d")
    for msg_id in list_messages(service, f"in:inbox after:{cutoff}"):
        try:
            h = get_headers(service, msg_id)
            msg_labels = set(h.get("_labels", []))
            sender = extract_email(h.get("from", ""))
            if sender and msg_labels & zz_label_ids and sender not in whitelist:
                whitelist.add(sender)
                blocklist.discard(sender)
                rescued += 1
        except HttpError:
            pass
    if rescued:
        acct["whitelist"] = sorted(whitelist)
        acct["blocklist"] = sorted(blocklist)
        log.info(f"Manual rescues: whitelisted {rescued} senders")


def _archive_labeled_inbox(service, label_ids: dict) -> None:
    """Remove INBOX from any message that already has a Zz.* label - keeps label and unread status."""
    archived = 0
    for label_name, label_id in label_ids.items():
        for msg_id in list_messages(service, f"in:inbox label:{label_name}"):
            try:
                _modify(service, msg_id, {"removeLabelIds": ["INBOX"]})
                archived += 1
            except HttpError:
                pass
    if archived:
        log.info(f"Archived {archived} already-labeled messages out of inbox")


def _mark_spam_read(service) -> None:
    ids = list_messages(service, "in:spam is:unread")
    if not ids:
        return
    for msg_id in ids:
        try:
            _modify(service, msg_id, {"removeLabelIds": ["UNREAD"]})
        except HttpError:
            pass
    log.info(f"Marked {len(ids)} spam messages as read")


# ---------------------------------------------------------------------------
# Onboarding sequence (runs once per account)
# ---------------------------------------------------------------------------

def onboard(service, label_ids: dict, acct: dict) -> None:
    log.info("Onboarding: starting first-time setup")
    started = int(time.time())

    # Seed whitelist from full 90-day history
    cutoff = _date_ago(ONBOARDING_HISTORY_DAYS)
    bidirectional = _collect_bidirectional(service, cutoff)
    whitelist = set(acct["whitelist"])
    new_addrs = bidirectional - whitelist
    if new_addrs:
        acct["whitelist"] = sorted(whitelist | new_addrs)
        log.info(f"Onboarding: seeded whitelist with {len(new_addrs)} contacts")

    # Scan vaporize folder for any existing manual blocks
    _scan_vaporize(service, acct)

    # Bulk triage entire inbox (read and unread)
    _triage(service, label_ids, acct, query="in:inbox")

    # Archive any already-labeled messages still sitting in inbox
    _archive_labeled_inbox(service, label_ids)

    # Mark all spam read
    _mark_spam_read(service)

    acct["last_scan"] = started
    acct["onboarded"] = True
    log.info("Onboarding complete")


# ---------------------------------------------------------------------------
# Ongoing sequence (every run after onboarding)
# ---------------------------------------------------------------------------

def ongoing(service, label_ids: dict, acct: dict) -> None:
    # Incremental whitelist sync: only look at mail newer than the previous run.
    # Record the start time now, so mail that arrives while we run is seen next time.
    started = int(time.time())
    since = acct.get("last_scan") or started - FALLBACK_LOOKBACK_HOURS * 3600
    after = max(0, int(since) - SCAN_OVERLAP_SECONDS)
    sent_to, recv_from = _collect_recent(service, after, min_ms=after * 1000)
    whitelist = set(acct["whitelist"])
    blocklist = set(acct["blocklist"])
    bidirectional = sent_to & recv_from
    # Friendships whose two halves landed in different runs (you wrote Monday, they replied
    # Thursday): look back for the missing half of every one-sided address.
    split = _complete_half_friendships(service, sent_to, recv_from, skip=whitelist | blocklist)
    if split:
        log.info(f"Whitelist: {len(split)} contacts completed from earlier mail")
    new_addrs = (bidirectional | split) - whitelist
    if new_addrs:
        acct["whitelist"] = sorted(whitelist | new_addrs)
        log.info(f"Whitelist: added {len(new_addrs)} new contacts")

    # Detect manual rescues: inbox messages with a Zz.* label = user moved them back
    _detect_manual_rescues(service, label_ids, acct)

    # Vaporize scan, spam cleanup, triage
    _scan_vaporize(service, acct)
    _mark_spam_read(service)
    _triage(service, label_ids, acct, query="in:inbox is:unread")

    # Only advance the marker once the whole run succeeded.
    acct["last_scan"] = started


# ---------------------------------------------------------------------------
# Per-account entry point
# ---------------------------------------------------------------------------

def _token_help(email: str, slot: int | None) -> str:
    """One-line, copy-pasteable instructions for replacing a dead Gmail token.
    Never includes the token itself."""
    secret = f"GMAIL_ACCOUNT_{slot}" if slot else "its GMAIL_ACCOUNT_N secret"
    return (
        f"Gmail access for {email} has expired or was revoked. "
        f"To fix it: on your computer run `python auth_setup.py --credentials client_secret.json`, "
        f"sign in as {email}, then update the {secret} secret to `{email}:<new token json>`. "
        f"If your Google OAuth app is still in Testing status, publish it first or the new "
        f"token will expire in 7 days."
    )


def run_account(email: str, token_json: str, state: dict, slot: int | None = None) -> bool:
    """Process one account. Returns True on success, False if it failed.
    `slot` is the number N of its GMAIL_ACCOUNT_N secret, used in error help."""
    log.info(f"--- Processing {email} ---")
    try:
        service = build_service(token_json)
        label_ids = ensure_labels(service)
        acct = account_state(state, email)

        if not acct.get("onboarded"):
            onboard(service, label_ids, acct)
        else:
            ongoing(service, label_ids, acct)
        return True

    except RefreshError as e:
        help_text = _token_help(email, slot)
        log.error(f"Failed to process {email}: Google rejected the saved token. Google said: {e}")
        log.error(help_text)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            # Shows up as a red annotation on the workflow run summary page.
            print(f"::error title=Gmail token expired for {email}::{help_text}", flush=True)
        return False

    except Exception as e:
        log.error(f"Failed to process {email}: {type(e).__name__}: {e}")
        return False


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    global DRY_RUN
    parser = argparse.ArgumentParser(description="ZzMail Gmail organizer")
    parser.add_argument("--dry-run", action="store_true",
                        help="read mail and log what would change, but modify nothing")
    args = parser.parse_args()
    DRY_RUN = args.dry_run or _env_flag("ZZMAIL_DRY_RUN")
    if DRY_RUN:
        log.info("[DRY RUN] enabled: no mail, labels, or state will be changed")

    state = load_state()

    accounts = []
    i = 1
    while True:
        val = os.environ.get(f"GMAIL_ACCOUNT_{i}")
        if not val:
            break
        email, _, token_json = val.partition(":")
        if email and token_json:
            accounts.append((email.strip(), token_json.strip(), i))
        i += 1

    if not accounts:
        log.error("No accounts configured. Set GMAIL_ACCOUNT_1, GMAIL_ACCOUNT_2, ... env vars.")
        sys.exit(1)

    before = copy.deepcopy({k: v for k, v in state.items() if k != "_sha"})
    results = [run_account(email, token_json, state, slot) for email, token_json, slot in accounts]

    if state_changed(before, state):
        save_state(state)
    else:
        log.info("state.json unchanged, nothing to commit")
    if DRY_RUN:
        log.info(f"[DRY RUN] complete: {_dry_run_changes} message changes would be made")
    if not all(results):
        log.error("One or more accounts failed. See log above.")
        sys.exit(1)
    log.info("Done.")


if __name__ == "__main__":
    main()
