"""Bare minimum tests. Run from the project root: python3 -m unittest discover tests"""
import copy
import pathlib
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import tracker  # noqa: E402

BASE = {"schema": tracker.SCHEMA, "updated": "2026-01-01", "catalog_cursor": 100, "changelog": [],
        "providers": [{"id": "acme", "name": "Acme", "catalog_prefixes": ["acme"]}],
        "models": [{"id": "acme-one", "provider": "acme", "name": "One", "status": "current", "tier": "flagship",
                    "best_for": "testing", "sources": ["https://example.com"], "openrouter_id": "acme/one",
                    "price_in": 1.0, "price_out": 2.0, "context_tokens": 1000}]}


def entry(cid, created, prompt="0.000001", outputs=("text",)):
    return {"id": cid, "name": cid, "created": created, "context_length": 1000,
            "pricing": {"prompt": prompt, "completion": "0.000002"},
            "architecture": {"output_modalities": list(outputs)}, "top_provider": {}}


class TrackerTests(unittest.TestCase):
    def test_page_loads_the_data_file(self):
        self.assertIn('fetch("models.json")', (tracker.ROOT / "template.html").read_text())

    @unittest.skipUnless(tracker.DATA.exists(), "site branch is not checked out in site/")
    def test_site_data_is_valid(self):
        self.assertEqual(tracker.validate(tracker.load()), [])

    def test_validate_catches_bad_model(self):
        data = copy.deepcopy(BASE)
        data["models"].append({"id": "acme-one", "provider": "nobody", "status": "x", "tier": "y"})
        self.assertTrue(len(tracker.validate(data)) >= 4)
        data = tracker.apply_patch(copy.deepcopy(BASE), {"schema": 0, "models": [{"id": "acme-one", "best_for_v2": "x"}]})
        self.assertEqual(tracker.validate(data), ["schema: the data is version 0, the scripts and page expect 1",
                                                  "acme-one: unknown field best_for_v2"])
        data = tracker.apply_patch(copy.deepcopy(BASE), {"models": [{"id": "acme-one", "price_in": "about 2"}],
                                                         "changelog": [{"text": "x", "kind": "note", "extra": 1}]})
        self.assertEqual(tracker.validate(data), ["acme-one: price_in must be a number of at least 0, not 'about 2'"])
        data["models"][0]["price_in"] = float("nan")  # the page could not load a file holding NaN
        self.assertEqual(len(tracker.validate(data)), 1)
        for url in ("https://evil.example\\@good.example/", "https://a@good.example/", "https://good.example/a b"):
            self.assertFalse(tracker.plain_address(url), url)
        self.assertTrue(tracker.plain_address("https://good.example/@team/pricing"))
        data["models"][0]["price_in"] = 1.0
        data["changelog"][0]["extra"] = 1  # apply keeps only known keys of a change note; a hand edit may not
        self.assertEqual(tracker.validate(data), [f"the change note of {data['changelog'][0]['date']}: unknown field extra"])

    def test_page_and_data_share_one_contract(self):
        page = (tracker.ROOT / "template.html").read_text()
        self.assertEqual(int(re.search(r"const SCHEMA = (\d+)", page).group(1)), tracker.SCHEMA)
        groups = {"m": "models", "p": "providers", "t": "tools", "h": "harnesses", "e": "changelog", "DATA.summary": "summary"}
        read = {(v, f) for v, f in re.findall(r"\b([mpthe]|DATA\.summary)\.([a-z_]+)\b(?![\w(])", page)
                if f not in ("dataset", "key", "target")}  # t is also a button, and e an event
        self.assertEqual(sorted(f"{v}.{f}" for v, f in read if f not in tracker.FIELDS[groups[v]]), [])

    def test_catalog_shape_guard(self):
        catalog = [entry(f"other/m{i}", 1) for i in range(tracker.CATALOG_MIN)] + [entry("acme/one", 1)]
        tracker.check_catalog_shape(BASE, catalog)
        for bad in (None, catalog[:10], [{"id": c["id"]} for c in catalog], catalog[:-1]):
            data = copy.deepcopy(BASE)
            data["models"] += [{**data["models"][0], "id": f"acme-{i}", "openrouter_id": f"acme/{i}"} for i in range(3)]
            with self.assertRaises(ValueError):
                tracker.check_catalog_shape(data, bad)

    def test_apply_adds_and_logs(self):
        data = copy.deepcopy(BASE)
        patch = {"models": [{"id": "acme-two", "provider": "acme", "name": "Two", "status": "current",
                             "tier": "fast", "best_for": "speed", "sources": ["https://example.com"]},
                            {"id": "acme-one", "status": "deprecated"}]}
        tracker.apply_patch(data, patch, date="2026-02-01")
        self.assertEqual(data["models"][1]["first_seen"], "2026-02-01")
        self.assertEqual(data["models"][0]["status"], "deprecated")
        self.assertEqual([e["kind"] for e in data["changelog"]], ["status", "added"])
        tracker.apply_patch(data, {"models": [{"id": "acme-one", "price_in": 1.5}]}, date="2026-02-02")  # a review's price
        self.assertEqual(data["changelog"][0]["text"], "One input price changed from $1 to $1.50 per million tokens")

    def test_summary_is_stored_and_news_lists_later_changes(self):
        data = tracker.apply_patch(copy.deepcopy(BASE), {"summary": "Acme shipped One."}, date="2026-01-10")
        self.assertEqual(data["summary"], {"text": "Acme shipped One.", "date": "2026-01-10", "covers": 0})
        tracker.apply_patch(data, {"changelog": [{"text": "same day, later", "provider": "acme"}]}, date="2026-01-10")
        self.assertEqual([c["text"] for c in tracker.news(data)["changes"]], ["same day, later"])
        tracker.apply_patch(data, {"summary": "Acme shipped One."}, date="2026-01-12")  # confirming it covers the new note
        self.assertEqual((data["summary"]["date"], tracker.news(data)["changes"]), ("2026-01-10", []))

    def test_apply_twice_changes_nothing(self):
        data = copy.deepcopy(BASE)
        patch = {"models": [{"id": "acme-one", "status": "deprecated"}], "changelog": [{"text": "Plans renamed"}],
                 "tools": [{"id": "wrench", "name": "Wrench", "about": "A tool", "sources": ["https://example.com"]}]}
        once = copy.deepcopy(tracker.apply_patch(data, copy.deepcopy(patch), date="2026-02-01"))
        self.assertEqual(tracker.apply_patch(data, copy.deepcopy(patch), date="2026-02-01"), once)

    def test_check_syncs_price_and_finds_new(self):
        data = copy.deepcopy(BASE)
        catalog = [entry("acme/one", 50, prompt="0.000003"), entry("acme/two", 200), entry("acme/two:batch", 200),
                   entry("acme/painter", 200, outputs=("image",)), entry("other/thing", 200)]
        pending = tracker.check(data, catalog, date="2026-02-01")
        self.assertEqual(data["models"][0]["price_in"], 3.0)
        self.assertEqual([p["openrouter_id"] for p in pending], ["acme/two"])
        self.assertEqual(data["updated"], "2026-02-01")
        quiet = copy.deepcopy(BASE)
        tracker.check(quiet, [entry("acme/one", 50, prompt="0.000001"), entry("other/thing", 999)], date="2026-02-01")
        self.assertEqual((quiet["updated"], quiet["catalog_cursor"]), ("2026-01-01", 100))  # nothing real changed
        # Repeating the check before apply must find the same pending models, not lose them.
        self.assertEqual(tracker.check(data, catalog, date="2026-02-01"), pending)
        # Only the new-models patch moves the marker on; any other patch (a review, a summary) leaves it.
        tracker.apply_patch(data, {"summary": "News."}, date="2026-02-01")
        self.assertEqual(data["catalog_cursor"], 100)
        tracker.apply_patch(data, {}, date="2026-02-01", pending=pending)
        self.assertEqual(data["catalog_cursor"], 200)
        self.assertEqual(tracker.check(data, catalog, date="2026-02-01"), [])

    def test_a_provider_with_pages_to_watch_is_reviewed_even_if_not_primary(self):
        data = copy.deepcopy(BASE)
        data["providers"][0].update({"primary": False, "watch": ["https://example.com/pricing"]})
        self.assertIn(data["providers"][0]["id"], [t["id"] for t in tracker.review_targets(data)])
        data["providers"][0].pop("watch")
        self.assertNotIn(data["providers"][0]["id"], [t["id"] for t in tracker.review_targets(data)])

    def test_family_links_must_point_at_tracked_models(self):
        data = copy.deepcopy(BASE)
        tracker.apply_patch(data, {"models": [{"id": "acme-one", "based_on": "acme-ghost", "replaces": "acme-one"}]})
        self.assertEqual(len(tracker.validate(data)), 2)
        pending = tracker.check(copy.deepcopy(BASE), [entry("acme/two", 200)], date="2026-02-01")
        self.assertEqual(pending[0]["siblings"][0]["id"], "acme-one")  # the helper is given ids it may link to

    def test_patch_that_changes_nothing_keeps_the_date_and_bad_addresses_fail(self):
        data = tracker.apply_patch(copy.deepcopy(BASE), {"models": [{"id": "acme-one", "status": "current"}]}, date="2026-03-01")
        self.assertEqual(data["updated"], "2026-01-01")
        tracker.apply_patch(data, {"providers": [{"id": "ghost"}], "models": [{"id": "acme-one", "sources": ["javascript:alert(1)"]}]})
        self.assertEqual(len(tracker.validate(data)), 2)
        with self.assertRaises(ValueError):
            tracker.apply_patch(data, {"models": [{"openrouter_id": "acme/unknown", "tier": "fast"}]})


    def test_new_card_is_filled_from_the_catalog_row(self):
        data = copy.deepcopy(BASE)
        pending = [{"openrouter_id": "acme/two.5", "provider": "acme", "name": "Acme: Two", "released": "2026-02-01",
                    "description": "x", "context": "y", "price_in": 1.5, "price_out": 3.0, "context_tokens": 2000, "modalities": ["text"]}]
        patch = {"models": [{"openrouter_id": "acme/two.5", "tier": "fast", "best_for": "speed",
                             "sources": ["https://example.com"]}]}
        tracker.apply_patch(data, patch, date="2026-02-02", pending=pending)
        card = data["models"][1]
        self.assertEqual((card["id"], card["name"], card["price_in"], card["status"]), ("acme-two-5", "Two", 1.5, "current"))
        self.assertNotIn("description", card)
        self.assertNotIn("context", card)
        self.assertEqual(tracker.validate(data), [])
        again = {"models": [{"openrouter_id": "acme/two.5", "tier": "flagship", "best_for": "other"}]}
        with mock.patch("sys.stderr"):  # the id is taken: skipped with a warning, not overwritten
            tracker.apply_patch(data, again, date="2026-02-03", pending=pending)
        self.assertEqual((len(data["models"]), data["models"][1]["tier"]), (2, "fast"))
        twins = [{**pending[0], "openrouter_id": f"{p}/three"} for p in ("acme", "acme-labs")]
        with mock.patch("sys.stderr"):
            tracker.apply_patch(data, {"models": [{"openrouter_id": t["openrouter_id"], "tier": "fast", "best_for": "x",
                                                   "sources": ["https://example.com"]} for t in twins]}, pending=twins)
        self.assertEqual([m["id"] for m in data["models"]].count("acme-three"), 1)  # one listing under two prefixes

    def test_check_marks_retirement(self):
        data = copy.deepcopy(BASE)
        tracker.check(data, [{**entry("acme/one", 50), "expiration_date": "2026-03-01"}], date="2026-02-01")
        self.assertEqual((data["models"][0]["status"], data["models"][0]["retires"]), ("deprecated", "2026-03-01"))
        self.assertEqual(len(data["changelog"]), 1)
        tracker.check(data, [{**entry("acme/one", 50), "expiration_date": "2026-03-01"}], date="2026-02-02")
        self.assertEqual(len(data["changelog"]), 1)
        live = copy.deepcopy(BASE)
        tracker.check(live, [entry("other/thing", 50)], date="2026-02-03")
        self.assertIn("catalog_missing", live["models"][0])
        tracker.check(live, [entry("acme/one", 50)], date="2026-02-04")  # listed again
        self.assertNotIn("catalog_missing", live["models"][0])

    def test_bundle_only_replaces_a_build_folder(self):
        with mock.patch.object(tracker, "shutil") as files:  # nothing is deleted or copied, whatever happens
            for folder in (tracker.ROOT, tracker.SITE, tracker.ROOT / "tests", tracker.ROOT.parent / "elsewhere"):
                with self.assertRaises(SystemExit):
                    tracker.bundle(copy.deepcopy(BASE), folder)
            files.rmtree.assert_not_called()

    def test_review_flags_only_real_changes(self):
        data = {"providers": [], "tools": [{"id": "wrench", "name": "Wrench (formerly Spanner)", "sources": ["https://w.example/pricing"]}]}
        page = lambda price, title="Wrench pricing, December 2026": lambda url: (url, f"<title>{title}</title><p>Wrench Pro is {price} a month</p>")
        due, state, raw = tracker.review(data, {}, page("$10"), date="2026-01-01")
        self.assertEqual(due, [])  # first sight only sets the baseline
        self.assertEqual(tracker.review(data, state, page("$10", "Wrench pricing, January 2027"), date="2026-01-08")[0], [])  # date in title
        self.assertEqual(tracker.review(data, state, lambda url: None, date="2026-01-08")[0], [])  # unreadable is not a change
        self.assertIn("prices changed", tracker.review(data, state, page("$12"), date="2026-01-08")[0][0]["reasons"][0])
        self.assertIn("no longer exists", tracker.review(data, state, lambda url: "gone", date="2026-01-08")[0][0]["reasons"][0])
        added = {"wrench": {**state["wrench"], "pages": {}}}  # a newly watched address that is missing is not a change
        with mock.patch("sys.stderr"):
            self.assertEqual(tracker.review(data, added, lambda url: "gone", date="2026-01-08")[0], [])
        moved = lambda url: ("https://spanner.example/pricing", "<title>Spanner pricing</title><p>Spanner Pro is $10 a month</p>")
        self.assertEqual(len(tracker.review(data, state, moved, date="2026-01-08")[0][0]["reasons"]), 3)  # address, name, title
        self.assertIn("not reviewed since", tracker.review(data, state, page("$10"), date="2026-06-01")[0][0]["reasons"][0])

    def test_helpers_get_page_text_not_addresses(self):
        html = "<title>Wrench</title><script>var x = '$99'</script><p>About us</p><table><tr><td>Pro</td><td>$12 a month</td></tr><tr><td>Max</td><td>$40 a month</td></tr></table>"
        self.assertEqual(tracker.extract(html, focus=["$40"]), "Max | $40 a month\nPro | $12 a month")
        noisy = tracker.fingerprint("<p>$12 a month, machines at $0.131077 an hour, tokens at $0.008</p>", "https://w.example/", ["x"])
        self.assertEqual(noisy["prices"], ["$0.008", "$12"])
        data = {"providers": [{"id": "acme", "name": "Acme", "watch": ["https://acme.example/models"]}]}
        rows = tracker.add_context([{"provider": "acme", "name": "Acme: Two"}], data,
                                   fetch=lambda url: (url, "<p>Two is our fastest model.</p><p>One is older.</p>"))
        self.assertEqual(rows[0]["context"], "From https://acme.example/models:\nTwo is our fastest model.")


if __name__ == "__main__":
    unittest.main()
