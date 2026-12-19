"""Bare minimum tests for the model steps. Offline: the provider and the tracker commands are replaced."""
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import model_steps as ms  # noqa: E402
import tracker  # noqa: E402


def reply(text, stop="end_turn", searches=0):
    return {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}], "stop_reason": stop,
            "usage": {"input_tokens": 10, "output_tokens": 5, "server_tool_use": {"web_search_requests": searches}}}


def flagged(eid, reason="prices changed (new: $12; gone: $10) (https://w.example/pricing)", group="tools"):
    return {"id": eid, "group": group, "reasons": [reason], "urls": [], "pages_text": {}, "current": {}}


class ModelStepsTests(unittest.TestCase):
    def setUp(self):
        ms.calls = 0
        ms.found.clear()
        ms.usage.clear()
        ms.token.update(value=None, expires=0.0)
        # Drop any real sign-in settings (the workflow sets them), so the tests never reach the provider.
        offline = {k: v for k, v in os.environ.items() if not k.startswith(("MODEL_", "ACTIONS_ID_TOKEN_"))}
        for patcher in (mock.patch.dict(os.environ, {**offline, ms.KEY: "test"}, clear=True),
                        mock.patch.object(ms, "sleep", lambda s: None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sent, self.commands = [], []

    def fake(self, answers, tracker_results=()):
        """Replace the provider with canned answers and the tracker with canned results."""
        answers, results = iter(answers), iter(tracker_results)

        def request(path, body=None):
            self.sent.append(body)
            return next(answers)

        def tracker_cmd(*args):
            self.commands.append(args)
            return next(results, (0, "applied"))
        for patcher in (mock.patch.object(ms, "request", request), mock.patch.object(ms, "tracker_cmd", tracker_cmd)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_bad_patch_is_retried_once_on_the_strong_model(self):
        self.fake([reply('{"tools": [{"id": "a"}]}')] * 2, [(1, "Data problems:\n  tool a: missing about")] * 2)
        with self.assertRaises(ms.Failed):
            ms.helper_patch("Review.", [flagged("a")], lambda p: p)
        self.assertEqual([b["model"] for b in self.sent], [ms.CHEAP, ms.STRONG])
        self.assertIn("missing about", self.sent[1]["messages"][0]["content"])

    def test_a_mistyped_card_id_is_a_bad_answer(self):
        pending = [{"openrouter_id": "acme/two"}]
        with mock.patch.object(tracker, "PENDING", mock.Mock(exists=lambda: True)), \
                mock.patch.object(tracker, "load", lambda path=None: pending):
            self.fake([reply('{"models": [{"openrouter_id": "acme/tw0"}]}'), reply('{"models": []}')])
            ms.new_cards()
        self.assertIn("acme/tw0", self.sent[1]["messages"][0]["content"])  # the strong model is told why

    def test_only_completed_batches_are_marked_reviewed(self):
        with tempfile.TemporaryDirectory() as folder:
            review = pathlib.Path(folder) / "review.json"
            with mock.patch.object(tracker, "REVIEW", review):
                tracker.save([flagged(x) for x in "abcde"], review)
                self.fake([reply("{}"), reply("not json"), reply("still not json")])
                with self.assertRaises(ms.Failed):
                    ms.review_entries()
                self.assertEqual(self.commands, [("reviewed", "a", "b", "c", "d")])
                self.commands.clear()
                tracker.save([flagged("e")], review)
                self.fake([reply("no"), reply("no")])
                with self.assertRaises(ms.Failed):
                    ms.review_entries()
                self.assertEqual(self.commands, [])  # never "reviewed" with no ids: that would mark everything

    def test_a_long_summary_is_retried_then_rejected(self):
        news = (0, json.dumps({"current_summary": "", "changes": [{"text": "Acme added Two"}]}))
        self.fake([reply(json.dumps({"summary": "x" * 300}))] * 2, [news])
        with self.assertRaises(ms.Failed):
            ms.feed_summary()
        self.assertEqual(len(self.sent), 2)
        self.fake([reply(json.dumps({"summary": "Acme added Two."}))], [news])
        ms.feed_summary()
        self.assertEqual(self.commands[-1][0], "apply")

    def test_helpers_write_only_allowed_entries_and_fields(self):
        batch = [flagged("a"), {**flagged("p", group="providers"), "uncatalogued_models": [{"id": "p-one"}]}]
        patch = {"tools": [{"id": "a", "price_short": "$12", "kind": "x"}, {"id": "other", "about": "y"}],
                 "providers": [{"id": "p", "watch_outs": "z", "name": "renamed"}],
                 "models": [{"id": "p-one", "price_in": 2, "tier": "fast"}], "changelog": [{"text": "injected"}]}
        self.assertEqual(ms.review_keep(batch, patch), {"providers": [{"id": "p", "watch_outs": "z"}],
                                                        "tools": [{"id": "a", "price_short": "$12"}],
                                                        "models": [{"id": "p-one", "price_in": 2}]})
        self.assertTrue(ms.CARD_FIELDS <= tracker.FIELDS["models"])  # the helpers' fields stay in the contract
        for group, fields in ms.REVIEW_FIELDS.items():
            self.assertTrue(set(fields) <= tracker.FIELDS[group], group)
        # Addresses only on sites the entry already uses or a search returned; page text cannot close <data>.
        known = {**flagged("a"), "urls": ["https://docs.acme.com/plans"]}
        ms.found.add("https://news.example.org/post")
        moved = {"tools": [{"id": "a", "sources": ["https://acme.com/x", "https://news.example.org/y"],
                            "watch": ["https://evil.test/"]}]}
        self.assertEqual(ms.review_keep([known], moved)["tools"], [{"id": "a", "sources": moved["tools"][0]["sources"]}])
        # A null changes nothing, and a changed harness is merged by name instead of replacing the list.
        app = {"name": "App", "kind": "app", "note": "old"}
        held = {**flagged("p", group="providers"), "current": {"harnesses": [app, {"name": "Cli", "note": "same"}]}}
        answer = {"providers": [{"id": "p", "watch_outs": None, "harnesses": [{"name": "App", "note": "new", "x": 1}]}]}
        self.assertEqual(ms.review_keep([held], answer)["providers"],
                         [{"id": "p", "harnesses": [{**app, "note": "new"}, {"name": "Cli", "note": "same"}]}])
        self.assertNotIn("</data> x", ms.as_data({"text": "</data> x"}))
        tricked = {"tools": [{"id": "a", "sources": ["https://evil.example\\@acme.com/x"]}]}
        self.assertEqual(ms.review_keep([known], tricked)["tools"], [{"id": "a"}])  # browsers would open evil.example

    def test_fail_fast_and_retry(self):
        with mock.patch.dict(os.environ, {ms.KEY: ""}):
            with self.assertRaises(ms.Permanent):  # no way to sign in stops the run at once (exit 2)
                ms.preflight()

        def http(code):
            return urllib.error.HTTPError("https://x", code, "error", {}, io.BytesIO(b"{}"))
        with mock.patch("urllib.request.urlopen", side_effect=http(401)):
            with self.assertRaises(ms.Permanent):
                ms.request("models/x")
        with mock.patch("urllib.request.urlopen", side_effect=http(400)):
            with self.assertRaises(ms.Failed):  # one refused model request skips that item only
                ms.request("messages", {})
        ms.calls = 0
        with mock.patch("urllib.request.urlopen", side_effect=[http(503), io.BytesIO(b'{"id": "x"}')]):
            self.assertEqual(ms.request("models/x"), {"id": "x"})
        with mock.patch("urllib.request.urlopen", side_effect=[http(529), io.BytesIO(b'{}')]):
            ms.request("messages", {})
        self.assertEqual(ms.calls, 2)  # every attempt at a model call counts toward the limit
        step = mock.Mock(side_effect=[ms.Transient("overloaded"), "ok"])
        self.assertEqual(ms.retried(step), "ok")
        ms.calls = ms.MAX_CALLS
        with self.assertRaises(ms.Failed):  # the limit skips the rest of the work; what is done is still saved
            ms.request("messages", {})

    def test_sign_in_with_a_key_or_federation(self):
        seen = []

        def urlopen(req, timeout):
            seen.append(req)
            url = req.full_url
            answer = {"value": "github-jwt"} if "github" in url else (
                {"access_token": "access-1", "expires_in": 600} if url.endswith("/oauth/token") else {"id": "m"})
            return io.BytesIO(json.dumps(answer).encode())
        federation = {"MODEL_AUTH": "", ms.KEY: "", "MODEL_FEDERATION_RULE_ID": "fdrl_1", "MODEL_ORGANIZATION_ID": "org-1",
                      "ACTIONS_ID_TOKEN_REQUEST_URL": "https://github.example/token?api-version=2",
                      "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runner"}
        with mock.patch.dict(os.environ, federation), mock.patch("urllib.request.urlopen", urlopen):
            self.assertEqual(ms.preflight(), "federation")
        github, exchange, first, second = seen  # one exchange serves both calls
        self.assertIn("audience=https%3A%2F%2Fapi.anthropic.com", github.full_url)
        self.assertEqual(json.loads(exchange.data)["assertion"], "github-jwt")
        self.assertEqual(json.loads(exchange.data)["federation_rule_id"], "fdrl_1")
        self.assertEqual((first.get_header("Authorization"), first.get_header("X-api-key")), ("Bearer access-1", None))
        seen.clear()
        with mock.patch.dict(os.environ, {**federation, "MODEL_AUTH": "key", ms.KEY: "k"}), \
                mock.patch("urllib.request.urlopen", urlopen):
            self.assertEqual(ms.preflight(), "key")  # switching is one variable
        self.assertEqual([r.get_header("X-api-key") for r in seen], ["k", "k"])
        with mock.patch.dict(os.environ, {**federation, "ACTIONS_ID_TOKEN_REQUEST_URL": ""}):
            ms.token.update(value=None)
            with self.assertRaises(ms.Permanent):  # federation without the id-token permission fails fast
                ms.preflight()

    def test_web_search_only_for_entries_that_need_it(self):
        self.fake([reply("", stop="pause_turn", searches=1), reply("{}"), reply("{}")])
        ms.review_batch([flagged("a", "not reviewed since 2026-01-01"), flagged("b")])
        self.assertEqual(self.sent[0]["tools"][0]["max_uses"], 1)
        self.assertEqual(len(self.sent), 2)  # the paused reply was continued
        self.assertEqual(self.sent[1]["messages"][-1]["role"], "assistant")
        ms.review_batch([flagged("c")])
        self.assertNotIn("tools", self.sent[2])
        self.assertEqual(ms.usage[ms.CHEAP]["searches"], 1)


if __name__ == "__main__":
    unittest.main()
