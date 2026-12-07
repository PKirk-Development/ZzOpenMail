"""A tiny in-memory stand-in for the Gmail API client, just enough for ZzMail."""

import calendar
import re
import time


class _Call:
    def __init__(self, fn):
        self._fn = fn

    def execute(self):
        return self._fn()


class FakeGmail:
    """Mimics the parts of service.users().messages() and .labels() that ZzMail uses."""

    def __init__(self):
        self._msgs = {}      # id -> message dict
        self._labels = {}    # name -> id
        self._next = 0
        self.modify_calls = 0

    # -- test setup and inspection -----------------------------------------
    def add_message(self, sender, labels=("INBOX", "UNREAD"), subject="", snippet="",
                    to="me@example.com", cc="", bcc="", extra_headers=None, ts=None):
        self._next += 1
        msg_id = f"m{self._next}"
        self._msgs[msg_id] = {
            "from": sender, "to": to, "cc": cc, "bcc": bcc, "subject": subject,
            "snippet": snippet, "extra": dict(extra_headers or {}), "labels": set(labels),
            "ts": time.time() if ts is None else ts,   # seconds since the epoch
        }
        return msg_id

    def add_label(self, name):
        self._labels[name] = f"L_{name}"
        return self._labels[name]

    def labels_of(self, msg_id):
        return set(self._msgs[msg_id]["labels"])

    def snapshot(self):
        """A comparable copy of all mailbox state, for 'nothing changed' assertions."""
        return (
            {i: (m["from"], frozenset(m["labels"])) for i, m in self._msgs.items()},
            dict(self._labels),
        )

    def label_names(self):
        return set(self._labels)

    # -- API surface ----------------------------------------------------------
    def users(self):
        return _Users(self)

    def search(self, q):
        """Support only the query terms ZzMail uses. after: dates and epochs, from:"x" and to:"x" are honored."""
        label_ids = {i: n for n, i in self._labels.items()}
        terms = re.findall(r"label:Zz\. \w+|-?in:\w+|is:unread", q)
        # after:<unix seconds> is honored. after:YYYY/MM/DD date filters are ignored.
        epoch = re.search(r"after:(\d{9,})\b", q)
        after_ts = int(epoch.group(1)) if epoch else None
        day = re.search(r"after:(\d{4})/(\d{2})/(\d{2})", q)
        if day:
            after_ts = calendar.timegm((int(day.group(1)), int(day.group(2)), int(day.group(3)), 0, 0, 0))
        from_addr = re.search(r'from:"([^"]+)"', q)
        rcpt_addr = re.search(r'to:"([^"]+)"', q)
        out = []
        for msg_id, m in self._msgs.items():
            names = {label_ids.get(l, l) for l in m["labels"]}
            ok = after_ts is None or m["ts"] >= after_ts
            for t in terms:
                if t.startswith("label:"):
                    ok &= t[len("label:"):] in names
                elif t == "is:unread":
                    ok &= "UNREAD" in m["labels"]
                elif t == "in:anywhere":
                    pass
                elif t.startswith("-in:"):
                    ok &= t[len("-in:"):].upper() not in m["labels"]
                elif t.startswith("in:"):
                    ok &= t[len("in:"):].upper() in m["labels"]
            if from_addr:
                ok &= from_addr.group(1).lower() in m["from"].lower()
            if rcpt_addr:
                a = rcpt_addr.group(1).lower()
                ok &= any(a in m[f].lower() for f in ("to", "cc", "bcc"))
            if ok:
                out.append(msg_id)
        return out


class _Users:
    def __init__(self, fake):
        self.f = fake

    def messages(self):
        return _Messages(self.f)

    def labels(self):
        return _Labels(self.f)


class _Messages:
    def __init__(self, fake):
        self.f = fake

    def list(self, userId, q="", maxResults=100, pageToken=None):
        def run():
            ids = self.f.search(q)
            start = int(pageToken or 0)
            out = {"messages": [{"id": i} for i in ids[start:start + maxResults]]}
            if start + maxResults < len(ids):
                out["nextPageToken"] = str(start + maxResults)
            return out
        return _Call(run)

    def get(self, userId, id, format="full", metadataHeaders=None):
        def run():
            m = self.f._msgs[id]
            headers = [
                {"name": "From", "value": m["from"]},
                {"name": "To", "value": m["to"]},
                {"name": "Cc", "value": m["cc"]},
                {"name": "Bcc", "value": m["bcc"]},
                {"name": "Subject", "value": m["subject"]},
            ] + [{"name": k, "value": v} for k, v in m["extra"].items()]
            return {"id": id, "snippet": m["snippet"], "labelIds": sorted(m["labels"]),
                    "internalDate": str(int(m["ts"] * 1000)),
                    "payload": {"headers": headers}}
        return _Call(run)

    def modify(self, userId, id, body):
        def run():
            self.f.modify_calls += 1
            labels = self.f._msgs[id]["labels"]
            labels.update(body.get("addLabelIds", []))
            labels.difference_update(body.get("removeLabelIds", []))
            return {"id": id}
        return _Call(run)


class _Labels:
    def __init__(self, fake):
        self.f = fake

    def list(self, userId):
        return _Call(lambda: {"labels": [{"name": n, "id": i} for n, i in self.f._labels.items()]})

    def create(self, userId, body):
        return _Call(lambda: {"name": body["name"], "id": self.f.add_label(body["name"])})
