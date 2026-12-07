import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import filter as zz  # noqa: E402  (the module is named filter.py)
from tests.fake_gmail import FakeGmail  # noqa: E402

ME = "me@example.com"

logging.disable(logging.CRITICAL)  # keep test output quiet


def fresh_acct(**kw):
    acct = {"onboarded": False, "whitelist": [], "blocklist": []}
    acct.update(kw)
    return acct


class Base(unittest.TestCase):
    def setUp(self):
        self.g = FakeGmail()
        self.label_ids = zz.ensure_labels(self.g)

    def lid(self, name):
        return self.label_ids[name]


class TestExtractEmail(unittest.TestCase):
    def test_plain_and_display_name(self):
        self.assertEqual(zz.extract_email("a@b.com"), "a@b.com")
        self.assertEqual(zz.extract_email("Jane Doe <Jane.Doe@Example.COM>"), "jane.doe@example.com")

    def test_plus_addressing_kept(self):
        self.assertEqual(zz.extract_email("x <receipts+acct_1@stripe.com>"), "receipts+acct_1@stripe.com")

    def test_empty_and_garbage(self):
        self.assertEqual(zz.extract_email(""), "")
        self.assertEqual(zz.extract_email(None), "")
        self.assertEqual(zz.extract_email("no address here"), "")


class TestAccountState(unittest.TestCase):
    def test_creates_default_and_is_stable(self):
        state = {}
        a = zz.account_state(state, "x@example.com")
        self.assertEqual(a, {"onboarded": False, "last_scan": None, "whitelist": [], "blocklist": []})
        a["whitelist"].append("f@example.com")
        self.assertIs(zz.account_state(state, "x@example.com"), a)


class TestEnsureLabels(Base):
    def test_creates_all_four(self):
        self.assertEqual(self.g.label_names(), set(zz.LABELS))

    def test_no_duplicates_on_second_call(self):
        before = dict(self.label_ids)
        again = zz.ensure_labels(self.g)
        self.assertEqual(before, again)
        self.assertEqual(len(self.g.label_names()), 4)


class TestTriage(Base):
    def run_triage(self, whitelist=(), blocklist=(), query="in:inbox is:unread"):
        acct = fresh_acct(whitelist=list(whitelist), blocklist=list(blocklist))
        zz._triage(self.g, self.label_ids, acct, query=query)

    def assert_sorted(self, msg_id, label):
        labels = self.g.labels_of(msg_id)
        self.assertIn(self.lid(label), labels)
        self.assertNotIn("INBOX", labels, "labeled mail must be archived")
        self.assertIn("UNREAD", labels, "unread status must be kept")

    def test_blocklisted_sender_is_vaporized(self):
        m = self.g.add_message("Spam <bad@example.com>")
        self.run_triage(blocklist=["bad@example.com"])
        self.assert_sorted(m, "Zz. Vaporize")

    def test_blocklist_beats_whitelist(self):
        m = self.g.add_message("both@example.com")
        self.run_triage(whitelist=["both@example.com"], blocklist=["both@example.com"])
        self.assert_sorted(m, "Zz. Vaporize")

    def test_whitelisted_sender_untouched(self):
        m = self.g.add_message("friend@example.com", subject="Your receipt")
        self.run_triage(whitelist=["friend@example.com"])
        self.assertEqual(self.g.labels_of(m), {"INBOX", "UNREAD"})

    def test_receipt_in_subject(self):
        m = self.g.add_message("shop@example.com", subject="Order Confirmation #12")
        self.run_triage()
        self.assert_sorted(m, "Zz. Finances")

    def test_receipt_in_snippet(self):
        m = self.g.add_message("shop@example.com", snippet="Thanks for your purchase")
        self.run_triage()
        self.assert_sorted(m, "Zz. Finances")

    def test_receipt_rule_beats_news_rule(self):
        m = self.g.add_message("promo@example.com", subject="Billing update",
                               extra_headers={"List-Unsubscribe": "<mailto:u@example.com>"})
        self.run_triage()
        self.assert_sorted(m, "Zz. Finances")

    def test_news_by_list_unsubscribe_header(self):
        m = self.g.add_message("news@example.com", extra_headers={"List-Unsubscribe": "<x>"})
        self.run_triage()
        self.assert_sorted(m, "Zz. News")

    def test_news_by_precedence_bulk(self):
        m = self.g.add_message("news@example.com", extra_headers={"Precedence": "Bulk"})
        self.run_triage()
        self.assert_sorted(m, "Zz. News")

    def test_news_by_unsubscribe_in_snippet(self):
        m = self.g.add_message("news@example.com", snippet="Click to UNSUBSCRIBE")
        self.run_triage()
        self.assert_sorted(m, "Zz. News")

    def test_precedence_other_value_is_not_bulk(self):
        m = self.g.add_message("who@example.com", extra_headers={"Precedence": "list"})
        self.run_triage()
        self.assert_sorted(m, "Zz. Later")

    def test_fallback_is_later(self):
        m = self.g.add_message("stranger@example.com", subject="hello")
        self.run_triage()
        self.assert_sorted(m, "Zz. Later")

    def test_ongoing_query_skips_read_mail(self):
        m = self.g.add_message("stranger@example.com", labels=("INBOX",))
        self.run_triage()
        self.assertEqual(self.g.labels_of(m), {"INBOX"})

    def test_onboarding_query_includes_read_mail(self):
        m = self.g.add_message("stranger@example.com", labels=("INBOX",))
        self.run_triage(query="in:inbox")
        self.assertIn(self.lid("Zz. Later"), self.g.labels_of(m))
        self.assertNotIn("INBOX", self.g.labels_of(m))

    def test_sender_matching_is_case_insensitive(self):
        m = self.g.add_message("Friend <FRIEND@Example.com>")
        self.run_triage(whitelist=["friend@example.com"])
        self.assertEqual(self.g.labels_of(m), {"INBOX", "UNREAD"})


class TestRescueAndVaporize(Base):
    def test_moved_back_message_whitelists_sender(self):
        # In inbox AND carrying a Zz. label = user moved it back.
        self.g.add_message("rescued@example.com", labels=("INBOX", self.lid("Zz. News")))
        acct = fresh_acct(blocklist=["rescued@example.com"])
        zz._detect_manual_rescues(self.g, self.label_ids, acct)
        self.assertIn("rescued@example.com", acct["whitelist"])
        self.assertNotIn("rescued@example.com", acct["blocklist"])

    def test_plain_inbox_mail_is_not_a_rescue(self):
        self.g.add_message("someone@example.com")
        acct = fresh_acct()
        zz._detect_manual_rescues(self.g, self.label_ids, acct)
        self.assertEqual(acct["whitelist"], [])

    def test_regression_triaged_mail_is_never_mistaken_for_a_rescue(self):
        """The bug: labeled mail stayed in the inbox, so the next run whitelisted its sender."""
        self.g.add_message("newsletter@example.com", extra_headers={"List-Unsubscribe": "<x>"})
        self.g.add_message("stranger@example.com")
        acct = fresh_acct()
        zz._triage(self.g, self.label_ids, acct)
        zz._detect_manual_rescues(self.g, self.label_ids, acct)
        self.assertEqual(acct["whitelist"], [])

    def test_vaporize_folder_populates_blocklist(self):
        self.g.add_message("dropped@example.com", labels=(self.lid("Zz. Vaporize"),))
        acct = fresh_acct(whitelist=["dropped@example.com", "keep@example.com"])
        zz._scan_vaporize(self.g, acct)
        self.assertEqual(acct["blocklist"], ["dropped@example.com"])
        self.assertEqual(acct["whitelist"], ["keep@example.com"])

    def test_vaporize_scan_noop_when_empty(self):
        acct = fresh_acct(whitelist=["a@example.com"])
        zz._scan_vaporize(self.g, acct)
        self.assertEqual(acct["blocklist"], [])
        self.assertEqual(acct["whitelist"], ["a@example.com"])


class TestWhitelistSeeding(Base):
    def test_bidirectional_contacts_only(self):
        self.g.add_message(ME, labels=("SENT",), to="Both <both@example.com>, sentonly@example.com",
                           cc="cc@example.com")
        self.g.add_message("both@example.com", labels=("INBOX",))
        self.g.add_message("cc@example.com", labels=("INBOX",))
        self.g.add_message("receivedonly@example.com", labels=("INBOX",))
        result = zz._collect_bidirectional(self.g, "2026/01/01")
        self.assertEqual(result, {"both@example.com", "cc@example.com"})

    def test_sent_mail_is_not_counted_as_received(self):
        self.g.add_message(ME, labels=("SENT",), to="x@example.com")
        self.assertEqual(zz._collect_bidirectional(self.g, "2026/01/01"), set())


class TestHousekeeping(Base):
    def test_mark_spam_read(self):
        s = self.g.add_message("s@example.com", labels=("SPAM", "UNREAD"))
        zz._mark_spam_read(self.g)
        self.assertEqual(self.g.labels_of(s), {"SPAM"})

    def test_mark_spam_read_skips_when_nothing_to_do(self):
        self.g.add_message("s@example.com", labels=("SPAM",))
        zz._mark_spam_read(self.g)
        self.assertEqual(self.g.modify_calls, 0)

    def test_archive_labeled_inbox_keeps_label_and_unread(self):
        m = self.g.add_message("a@example.com", labels=("INBOX", "UNREAD", self.lid("Zz. Later")))
        plain = self.g.add_message("b@example.com")
        zz._archive_labeled_inbox(self.g, self.label_ids)
        self.assertEqual(self.g.labels_of(m), {"UNREAD", self.lid("Zz. Later")})
        self.assertIn("INBOX", self.g.labels_of(plain))

    def test_list_messages_pages_and_caps(self):
        for i in range(250):
            self.g.add_message(f"u{i}@example.com")
        self.assertEqual(len(zz.list_messages(self.g, "in:inbox")), 250)
        self.assertEqual(len(zz.list_messages(self.g, "in:inbox", max_results=120)), 120)


class TestOnboardAndOngoing(Base):
    def test_onboard_sets_flag_and_sorts_everything(self):
        self.g.add_message(ME, labels=("SENT",), to="friend@example.com")
        friend = self.g.add_message("friend@example.com", labels=("INBOX",))
        stranger = self.g.add_message("stranger@example.com", labels=("INBOX",))  # read mail too
        spam = self.g.add_message("junk@example.com", labels=("SPAM", "UNREAD"))
        acct = fresh_acct()
        zz.onboard(self.g, self.label_ids, acct)
        self.assertTrue(acct["onboarded"])
        self.assertEqual(acct["whitelist"], ["friend@example.com"])
        self.assertEqual(self.g.labels_of(friend), {"INBOX"})
        self.assertIn(self.lid("Zz. Later"), self.g.labels_of(stranger))
        self.assertNotIn("INBOX", self.g.labels_of(stranger))
        self.assertNotIn("UNREAD", self.g.labels_of(spam))

    def test_ongoing_does_not_whitelist_automated_senders(self):
        """Two consecutive ongoing runs must not turn labeled mail into whitelist entries."""
        self.g.add_message("noreply@shop.example.com", subject="Your receipt")
        acct = fresh_acct(onboarded=True)
        zz.ongoing(self.g, self.label_ids, acct)
        zz.ongoing(self.g, self.label_ids, acct)
        self.assertEqual(acct["whitelist"], [])

    def test_ongoing_rescue_then_future_mail_stays_in_inbox(self):
        self.g.add_message("rescued@example.com", labels=("INBOX", self.lid("Zz. Later")))
        acct = fresh_acct(onboarded=True)
        zz.ongoing(self.g, self.label_ids, acct)
        self.assertIn("rescued@example.com", acct["whitelist"])
        new = self.g.add_message("rescued@example.com")
        zz.ongoing(self.g, self.label_ids, acct)
        self.assertEqual(self.g.labels_of(new), {"INBOX", "UNREAD"})


class TestRunAccount(unittest.TestCase):
    def test_returns_false_and_does_not_raise_on_failure(self):
        from unittest import mock
        with mock.patch.object(zz, "build_service", side_effect=RuntimeError("boom")):
            self.assertFalse(zz.run_account("a@example.com", "{}", {"accounts": {}}))

    def test_returns_true_and_marks_onboarded(self):
        from unittest import mock
        g = FakeGmail()
        state = {"accounts": {}}
        with mock.patch.object(zz, "build_service", return_value=g):
            self.assertTrue(zz.run_account("a@example.com", "{}", state))
        self.assertTrue(state["accounts"]["a@example.com"]["onboarded"])


NOW = 1_800_000_000          # a fixed "current time" for the incremental scan tests
HOUR = 3600


class TestIncrementalScan(Base):
    """Ongoing runs only look at mail newer than the previous run's last_scan."""

    def run_ongoing(self, acct):
        from unittest import mock
        with mock.patch.object(zz.time, "time", return_value=NOW):
            zz.ongoing(self.g, self.label_ids, acct)

    def friend_pair(self, addr, ts):
        self.g.add_message(ME, labels=("SENT",), to=addr, ts=ts)
        self.g.add_message(addr, labels=("INBOX",), ts=ts)

    def test_only_mail_newer_than_last_scan_is_considered(self):
        last = NOW - 2 * HOUR
        self.friend_pair("old@example.com", last - HOUR)          # before the last run
        self.friend_pair("new@example.com", last + 30 * 60)       # after the last run
        acct = fresh_acct(onboarded=True, last_scan=last)
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], ["new@example.com"])

    def test_small_overlap_catches_late_indexed_mail(self):
        last = NOW - 2 * HOUR
        self.friend_pair("late@example.com", last - 5 * 60)       # 5 minutes before last run
        acct = fresh_acct(onboarded=True, last_scan=last)
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], ["late@example.com"])

    def test_last_scan_advances_to_run_start(self):
        acct = fresh_acct(onboarded=True, last_scan=NOW - 5 * HOUR)
        self.run_ongoing(acct)
        self.assertEqual(acct["last_scan"], NOW)

    def test_last_scan_not_advanced_when_run_fails(self):
        from unittest import mock
        acct = fresh_acct(onboarded=True, last_scan=NOW - 5 * HOUR)
        with mock.patch.object(zz.time, "time", return_value=NOW), \
                mock.patch.object(zz, "_triage", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                zz.ongoing(self.g, self.label_ids, acct)
        self.assertEqual(acct["last_scan"], NOW - 5 * HOUR)

    def test_missing_last_scan_falls_back_to_a_day(self):
        self.friend_pair("recent@example.com", NOW - 23 * HOUR)
        self.friend_pair("stale@example.com", NOW - 25 * HOUR)
        acct = fresh_acct(onboarded=True)   # no last_scan, like an account from an older version
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], ["recent@example.com"])
        self.assertEqual(acct["last_scan"], NOW)

    def test_gmail_is_asked_with_unix_seconds_not_a_date(self):
        from unittest import mock
        last = NOW - 2 * HOUR
        acct = fresh_acct(onboarded=True, last_scan=last)
        with mock.patch.object(zz.time, "time", return_value=NOW), \
                mock.patch.object(zz, "list_messages", wraps=zz.list_messages) as lm:
            zz.ongoing(self.g, self.label_ids, acct)
        queries = [c.args[1] for c in lm.call_args_list]
        expected = f"after:{last - zz.SCAN_OVERLAP_SECONDS}"
        self.assertTrue(any(q.startswith("in:sent") and expected in q for q in queries), queries)
        self.assertTrue(any("-in:sent" in q and expected in q for q in queries), queries)

    def test_exact_cutoff_is_enforced_even_if_gmail_returns_older_mail(self):
        # A date-only after: filter is ignored by the fake, like Gmail returning a whole day.
        self.friend_pair("old@example.com", NOW - 10 * HOUR)
        self.friend_pair("new@example.com", NOW - 1 * HOUR)
        result = zz._collect_bidirectional(self.g, "2026/01/01", min_ms=(NOW - 2 * HOUR) * 1000)
        self.assertEqual(result, {"new@example.com"})

    def test_onboarding_records_last_scan(self):
        from unittest import mock
        acct = fresh_acct()
        with mock.patch.object(zz.time, "time", return_value=NOW):
            zz.onboard(self.g, self.label_ids, acct)
        self.assertEqual(acct["last_scan"], NOW)

    def test_onboarding_still_uses_the_full_history_window(self):
        self.friend_pair("oldfriend@example.com", NOW - 60 * 24 * HOUR)   # 60 days ago
        acct = fresh_acct()
        from unittest import mock
        with mock.patch.object(zz.time, "time", return_value=NOW):
            zz.onboard(self.g, self.label_ids, acct)
        self.assertEqual(acct["whitelist"], ["oldfriend@example.com"])


class TestSplitFriendships(Base):
    """You write on Monday, they reply on Thursday: the halves land in different runs."""

    LAST = NOW - 2 * HOUR          # previous run
    LONG_AGO = NOW - 5 * 24 * HOUR # 5 days ago, long before the previous run

    def run_ongoing(self, acct):
        from unittest import mock
        with mock.patch.object(zz.time, "time", return_value=NOW):
            zz.ongoing(self.g, self.label_ids, acct)

    def acct(self, **kw):
        return fresh_acct(onboarded=True, last_scan=self.LAST, **kw)

    def test_old_sent_then_new_reply_is_whitelisted(self):
        self.g.add_message(ME, labels=("SENT",), to="pal@example.com", ts=self.LONG_AGO)
        self.g.add_message("pal@example.com", labels=("INBOX",), ts=NOW - HOUR)
        acct = self.acct()
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], ["pal@example.com"])

    def test_old_reply_then_new_sent_is_whitelisted(self):
        self.g.add_message("pal@example.com", labels=("INBOX",), ts=self.LONG_AGO)
        self.g.add_message(ME, labels=("SENT",), to="Pal <pal@example.com>", ts=NOW - HOUR)
        acct = self.acct()
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], ["pal@example.com"])

    def test_earlier_cc_counts_as_writing_to_them(self):
        self.g.add_message(ME, labels=("SENT",), to="other@example.com", cc="pal@example.com",
                           ts=self.LONG_AGO)
        self.g.add_message("pal@example.com", labels=("INBOX",), ts=NOW - HOUR)
        acct = self.acct()
        self.run_ongoing(acct)
        self.assertIn("pal@example.com", acct["whitelist"])

    def test_one_way_mail_is_not_a_friendship(self):
        self.g.add_message("newsletter@example.com", labels=("INBOX",), ts=NOW - HOUR)
        self.g.add_message(ME, labels=("SENT",), to="lonely@example.com", ts=NOW - HOUR)
        acct = self.acct()
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], [])

    def test_old_one_way_history_does_not_count_either(self):
        # They wrote to you a long time ago and you never replied. A new message from them
        # alone must not make them a friend.
        self.g.add_message("them@example.com", labels=("INBOX",), ts=self.LONG_AGO)
        self.g.add_message("them@example.com", labels=("INBOX",), ts=NOW - HOUR)
        acct = self.acct()
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], [])

    def test_other_half_older_than_the_lookback_is_ignored(self):
        too_old = NOW - (zz.ONBOARDING_HISTORY_DAYS + 30) * 24 * HOUR
        self.g.add_message(ME, labels=("SENT",), to="pal@example.com", ts=too_old)
        self.g.add_message("pal@example.com", labels=("INBOX",), ts=NOW - HOUR)
        acct = self.acct()
        self.run_ongoing(acct)
        self.assertEqual(acct["whitelist"], [])

    def test_blocked_and_already_whitelisted_addresses_cost_no_searches(self):
        from unittest import mock
        self.g.add_message("blocked@example.com", labels=("INBOX",), ts=NOW - HOUR)
        self.g.add_message("known@example.com", labels=("INBOX",), ts=NOW - HOUR)
        acct = self.acct(blocklist=["blocked@example.com"], whitelist=["known@example.com"])
        with mock.patch.object(zz.time, "time", return_value=NOW), \
                mock.patch.object(zz, "_exists") as exists:
            zz.ongoing(self.g, self.label_ids, acct)
        exists.assert_not_called()

    def test_searches_are_targeted_and_quoted(self):
        from unittest import mock
        self.g.add_message("pal+x@example.com", labels=("INBOX",), ts=NOW - HOUR)
        with mock.patch.object(zz.time, "time", return_value=NOW), \
                mock.patch.object(zz, "_exists", return_value=False) as exists:
            zz.ongoing(self.g, self.label_ids, self.acct())
        queries = [c.args[1] for c in exists.call_args_list]
        self.assertEqual(len(queries), 1)
        self.assertIn('to:"pal+x@example.com"', queries[0])
        self.assertTrue(queries[0].startswith("in:sent"))

    def test_a_failed_search_is_not_fatal(self):
        from unittest import mock
        from googleapiclient.errors import HttpError
        err = HttpError(mock.Mock(status=500), b"x")
        with mock.patch.object(zz, "list_messages", side_effect=err):
            self.assertFalse(zz._exists(self.g, "q"))

    def test_both_halves_in_one_window_still_works_without_extra_searches(self):
        from unittest import mock
        self.g.add_message(ME, labels=("SENT",), to="pal@example.com", ts=NOW - HOUR)
        self.g.add_message("pal@example.com", labels=("INBOX",), ts=NOW - HOUR)
        acct = self.acct()
        with mock.patch.object(zz.time, "time", return_value=NOW), \
                mock.patch.object(zz, "_exists") as exists:
            zz.ongoing(self.g, self.label_ids, acct)
        self.assertEqual(acct["whitelist"], ["pal@example.com"])
        exists.assert_not_called()

    def test_split_friend_stays_in_inbox_afterwards(self):
        self.g.add_message(ME, labels=("SENT",), to="pal@example.com", ts=self.LONG_AGO)
        reply = self.g.add_message("pal@example.com", labels=("INBOX", "UNREAD"), ts=NOW - HOUR)
        self.run_ongoing(self.acct())
        # Whitelisting happens before triage, so the reply is left alone in the inbox.
        self.assertEqual(self.g.labels_of(reply), {"INBOX", "UNREAD"})


class TestStateChanged(unittest.TestCase):
    T = 1_800_000_000

    def st(self, last_scan=None, **kw):
        a = {"onboarded": True, "whitelist": [], "blocklist": []}
        a.update(kw)
        if last_scan is not None:
            a["last_scan"] = last_scan
        return {"accounts": {"a@example.com": a}}

    def test_identical_state_is_unchanged(self):
        self.assertFalse(zz.state_changed(self.st(self.T - 600), self.st(self.T - 600), self.T))

    def test_only_last_scan_moving_is_unchanged(self):
        self.assertFalse(zz.state_changed(self.st(self.T - 1800), self.st(self.T), self.T))

    def test_new_whitelist_entry_is_a_change(self):
        self.assertTrue(zz.state_changed(self.st(self.T), self.st(self.T, whitelist=["f@example.com"]), self.T))

    def test_new_blocklist_entry_is_a_change(self):
        self.assertTrue(zz.state_changed(self.st(self.T), self.st(self.T, blocklist=["x@example.com"]), self.T))

    def test_onboarding_flag_is_a_change(self):
        self.assertTrue(zz.state_changed(self.st(onboarded=False), self.st(self.T, onboarded=True), self.T))

    def test_new_account_is_a_change(self):
        self.assertTrue(zz.state_changed({"accounts": {}}, self.st(self.T), self.T))

    def test_stale_last_scan_forces_a_save(self):
        old = self.T - zz.LAST_SCAN_MAX_AGE_SECONDS
        self.assertTrue(zz.state_changed(self.st(old), self.st(self.T), self.T))

    def test_just_under_the_age_limit_does_not_save(self):
        old = self.T - zz.LAST_SCAN_MAX_AGE_SECONDS + 60
        self.assertFalse(zz.state_changed(self.st(old), self.st(self.T), self.T))

    def test_account_with_no_saved_last_scan_is_saved_once(self):
        self.assertTrue(zz.state_changed(self.st(), self.st(self.T), self.T))


class TestMainOnlyCommitsOnChange(unittest.TestCase):
    NOW = 1_800_000_000

    def tearDown(self):
        zz.DRY_RUN = False
        zz._dry_run_changes = 0

    def run_main(self, state, mail=()):
        from unittest import mock
        g = FakeGmail()
        for sender in mail:
            g.add_message(sender, ts=self.NOW - 60)
        env = {"GMAIL_ACCOUNT_1": 'a@example.com:{"x": 1}', "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["filter.py"]), \
                mock.patch.object(zz.time, "time", return_value=self.NOW), \
                mock.patch.object(zz, "build_service", return_value=g), \
                mock.patch.object(zz, "load_state", return_value=state), \
                mock.patch.object(zz, "save_state") as save:
            zz.main()
        return save

    def state(self, last_scan, **kw):
        a = {"onboarded": True, "last_scan": last_scan, "whitelist": [], "blocklist": []}
        a.update(kw)
        return {"accounts": {"a@example.com": a}, "_sha": "abc"}

    def test_quiet_run_makes_no_commit(self):
        save = self.run_main(self.state(self.NOW - 1800))
        save.assert_not_called()

    def test_mail_being_sorted_alone_makes_no_commit(self):
        # Sorting mail changes Gmail, not state.json, unless a list changes.
        save = self.run_main(self.state(self.NOW - 1800), mail=["stranger@example.com"])
        save.assert_not_called()

    def test_new_contact_makes_a_commit(self):
        from unittest import mock
        g_state = self.state(self.NOW - 1800)
        with mock.patch.object(zz, "_complete_half_friendships", return_value={"pal@example.com"}):
            save = self.run_main(g_state)
        save.assert_called_once()
        self.assertEqual(g_state["accounts"]["a@example.com"]["whitelist"], ["pal@example.com"])

    def test_stale_last_scan_makes_a_commit(self):
        save = self.run_main(self.state(self.NOW - 7 * 3600))
        save.assert_called_once()

    def test_failed_account_still_exits_nonzero_without_a_commit(self):
        from unittest import mock
        env = {"GMAIL_ACCOUNT_1": 'a@example.com:{"x": 1}', "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["filter.py"]), \
                mock.patch.object(zz.time, "time", return_value=self.NOW), \
                mock.patch.object(zz, "build_service", side_effect=RuntimeError("boom")), \
                mock.patch.object(zz, "load_state", return_value=self.state(self.NOW - 1800)), \
                mock.patch.object(zz, "save_state") as save:
            with self.assertRaises(SystemExit) as cm:
                zz.main()
        self.assertEqual(cm.exception.code, 1)
        save.assert_not_called()


class TestDeadTokenMessage(unittest.TestCase):
    TOKEN = '{"refresh_token": "SUPER-SECRET-REFRESH-TOKEN", "client_secret": "SUPER-SECRET-CLIENT"}'

    def dead(self):
        from google.auth.exceptions import RefreshError
        return RefreshError("invalid_grant: Bad Request", {"error": "invalid_grant"})

    def run_account(self, slot, annotations=False, side_effect=None):
        import contextlib
        import io
        from unittest import mock
        buf = io.StringIO()
        env = {"GITHUB_ACTIONS": "true"} if annotations else {}
        logging.disable(logging.NOTSET)
        self.addCleanup(logging.disable, logging.CRITICAL)
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(zz, "build_service", side_effect=side_effect or self.dead()), \
                contextlib.redirect_stdout(buf), \
                self.assertLogs("zzmail", level="INFO") as cm:
            ok = zz.run_account("pal@example.com", self.TOKEN, {"accounts": {}}, slot)
        return ok, "\n".join(cm.output), buf.getvalue()

    def test_names_the_account_and_the_secret_to_replace(self):
        ok, logs, _ = self.run_account(2)
        self.assertFalse(ok)
        self.assertIn("pal@example.com has expired or was revoked", logs)
        self.assertIn("GMAIL_ACCOUNT_2", logs)
        self.assertIn("auth_setup.py", logs)
        self.assertIn("Testing status", logs)

    def test_without_a_slot_it_still_gives_useful_help(self):
        ok, logs, _ = self.run_account(None)
        self.assertFalse(ok)
        self.assertIn("GMAIL_ACCOUNT_N", logs)

    def test_token_and_secrets_never_appear_in_output(self):
        _, logs, out = self.run_account(1, annotations=True)
        for text in (logs, out):
            self.assertNotIn("SUPER-SECRET", text)

    def test_github_annotation_is_emitted_on_actions_only(self):
        _, _, out = self.run_account(3, annotations=True)
        self.assertTrue(out.startswith("::error title=Gmail token expired for pal@example.com::"), out)
        self.assertIn("GMAIL_ACCOUNT_3", out)
        self.assertEqual(out.count("\n"), 1, "annotation must be a single line")
        _, _, quiet = self.run_account(3, annotations=False)
        self.assertEqual(quiet, "")

    def test_other_errors_keep_the_generic_message(self):
        ok, logs, out = self.run_account(1, annotations=True, side_effect=RuntimeError("boom"))
        self.assertFalse(ok)
        self.assertIn("Failed to process pal@example.com: RuntimeError: boom", logs)
        self.assertNotIn("expired or was revoked", logs)
        self.assertEqual(out, "")

    def test_main_reports_the_right_secret_number(self):
        from unittest import mock
        seen = []
        real = zz.run_account

        def spy(email, token, state, slot=None):
            seen.append((email, slot))
            return True

        env = {"GMAIL_ACCOUNT_1": 'a@example.com:{"x": 1}', "GMAIL_ACCOUNT_2": 'b@example.com:{"x": 2}',
               "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["filter.py"]), \
                mock.patch.object(zz, "run_account", side_effect=spy), \
                mock.patch.object(zz, "load_state", return_value={"accounts": {}, "_sha": None}), \
                mock.patch.object(zz, "save_state"):
            zz.main()
        self.assertEqual(seen, [("a@example.com", 1), ("b@example.com", 2)])


class DryRunBase(unittest.TestCase):
    def setUp(self):
        self._orig = (zz.DRY_RUN, zz._dry_run_changes)
        zz.DRY_RUN = True
        zz._dry_run_changes = 0
        self.addCleanup(self._restore)

    def _restore(self):
        zz.DRY_RUN, zz._dry_run_changes = self._orig


class TestDryRun(DryRunBase):
    def seed(self, g):
        g.add_message(ME, labels=("SENT",), to="friend@example.com")
        g.add_message("friend@example.com", labels=("INBOX",))
        g.add_message("news@example.com", extra_headers={"List-Unsubscribe": "<x>"})
        g.add_message("shop@example.com", subject="Your receipt")
        g.add_message("stranger@example.com")
        g.add_message("junk@example.com", labels=("SPAM", "UNREAD"))

    def test_ensure_labels_creates_nothing(self):
        g = FakeGmail()
        ids = zz.ensure_labels(g)
        self.assertEqual(g.label_names(), set())
        self.assertEqual(set(ids), set(zz.LABELS))

    def test_ensure_labels_reuses_existing_ones(self):
        g = FakeGmail()
        real = g.add_label("Zz. News")
        ids = zz.ensure_labels(g)
        self.assertEqual(ids["Zz. News"], real)
        self.assertEqual(g.label_names(), {"Zz. News"})

    def test_onboarding_changes_nothing_but_counts_what_it_would_do(self):
        g = FakeGmail()
        self.seed(g)
        before = g.snapshot()
        acct = fresh_acct()
        zz.onboard(g, zz.ensure_labels(g), acct)
        self.assertEqual(g.snapshot(), before)
        self.assertEqual(g.modify_calls, 0)
        self.assertGreater(zz._dry_run_changes, 0)

    def test_ongoing_changes_nothing(self):
        g = FakeGmail()
        self.seed(g)
        before = g.snapshot()
        zz.ongoing(g, zz.ensure_labels(g), fresh_acct(onboarded=True))
        self.assertEqual(g.snapshot(), before)
        self.assertEqual(g.modify_calls, 0)

    def test_dry_run_reports_the_same_changes_a_real_run_makes(self):
        real, dry = FakeGmail(), FakeGmail()
        self.seed(real)
        self.seed(dry)
        zz.DRY_RUN = False
        zz.ongoing(real, zz.ensure_labels(real), fresh_acct(onboarded=True))
        zz.DRY_RUN = True
        zz._dry_run_changes = 0
        zz.ongoing(dry, zz.ensure_labels(dry), fresh_acct(onboarded=True))
        self.assertEqual(zz._dry_run_changes, real.modify_calls)

    def test_log_never_contains_sender_or_subject(self):
        g = FakeGmail()
        g.add_message("secret.person@example.com", subject="Private subject line")
        logging.disable(logging.NOTSET)
        self.addCleanup(logging.disable, logging.CRITICAL)
        with self.assertLogs("zzmail", level="INFO") as cm:
            zz.ongoing(g, zz.ensure_labels(g), fresh_acct(onboarded=True))
        text = "\n".join(cm.output)
        self.assertIn("[DRY RUN]", text)
        self.assertNotIn("secret.person", text)
        self.assertNotIn("Private subject", text)

    def test_save_state_makes_no_network_call(self):
        from unittest import mock
        with mock.patch.object(zz.requests, "put") as put:
            zz.save_state({"accounts": {}, "_sha": "abc"})
        put.assert_not_called()

    def test_load_state_reads_local_file_without_token(self):
        import json
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.json")
            with open(path, "w") as f:
                json.dump({"accounts": {"a@example.com": {"onboarded": True}}}, f)
            env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(zz, "LOCAL_STATE_PATH", path), \
                    mock.patch.object(zz.requests, "get") as get:
                state = zz.load_state()
            get.assert_not_called()
            self.assertTrue(state["accounts"]["a@example.com"]["onboarded"])

    def test_load_state_missing_local_file_starts_fresh(self):
        from unittest import mock
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(zz, "LOCAL_STATE_PATH", "/nonexistent/state.json"):
            self.assertEqual(zz.load_state()["accounts"], {})


class TestRealRunStillWrites(unittest.TestCase):
    def test_non_dry_run_modifies_and_creates_labels(self):
        self.assertFalse(zz.DRY_RUN)
        g = FakeGmail()
        m = g.add_message("stranger@example.com")
        zz.ongoing(g, zz.ensure_labels(g), fresh_acct(onboarded=True))
        self.assertEqual(g.label_names(), set(zz.LABELS))
        self.assertNotIn("INBOX", g.labels_of(m))


class TestEnvFlag(unittest.TestCase):
    def test_truthy_and_falsy_values(self):
        from unittest import mock
        for val, expected in [("1", True), ("true", True), ("TRUE", True), (" yes ", True),
                              ("", False), ("0", False), ("false", False), ("no", False)]:
            with mock.patch.dict(os.environ, {"ZZMAIL_DRY_RUN": val}):
                self.assertEqual(zz._env_flag("ZZMAIL_DRY_RUN"), expected, val)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(zz._env_flag("ZZMAIL_DRY_RUN"))


class TestMainDryRun(unittest.TestCase):
    def tearDown(self):
        zz.DRY_RUN = False
        zz._dry_run_changes = 0

    def _run_main(self, argv, env_extra=None):
        from unittest import mock
        g = FakeGmail()
        g.add_message("stranger@example.com")
        env = {"GMAIL_ACCOUNT_1": 'a@example.com:{"x": 1}', "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}
        env.update(env_extra or {})
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["filter.py"] + argv), \
                mock.patch.object(zz, "build_service", return_value=g), \
                mock.patch.object(zz, "load_state", return_value={"accounts": {}, "_sha": None}), \
                mock.patch.object(zz.requests, "put") as put:
            zz.main()
        return g, put

    def test_flag_enables_dry_run(self):
        g, put = self._run_main(["--dry-run"])
        self.assertEqual(g.modify_calls, 0)
        self.assertEqual(g.label_names(), set())
        put.assert_not_called()

    def test_env_var_enables_dry_run(self):
        g, put = self._run_main([], {"ZZMAIL_DRY_RUN": "1"})
        self.assertEqual(g.modify_calls, 0)
        put.assert_not_called()

    def test_default_is_a_real_run(self):
        from unittest import mock
        g = FakeGmail()
        g.add_message("stranger@example.com")
        env = {"GMAIL_ACCOUNT_1": 'a@example.com:{"x": 1}', "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, "argv", ["filter.py"]), \
                mock.patch.object(zz, "build_service", return_value=g), \
                mock.patch.object(zz, "load_state", return_value={"accounts": {}, "_sha": None}), \
                mock.patch.object(zz, "save_state") as save:
            zz.main()
        self.assertGreater(g.modify_calls, 0)
        save.assert_called_once()


if __name__ == "__main__":
    unittest.main()
