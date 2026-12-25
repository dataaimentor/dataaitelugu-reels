"""FreeLLMAPI: Sathwik's self-hosted OpenAI-compatible proxy, first in every text chain, optional."""

from __future__ import annotations

import io
import json
import os
import urllib.error
from unittest import mock

from agents import llm, store
from tests.test_agents import TempState

ENV = {"FREELLMAPI_BASE_URL": "https://proxy.example/v1/", "FREELLMAPI_API_KEY": "fl-key", "GROQ_API_KEY": "gq-key"}


class FreeLLMAPITests(TempState):
    def setUp(self):
        super().setUp()
        llm.set_fake(None)
        llm._exhausted.clear()
        cfg = store.config()
        cfg["models"]["text"] = [{"provider": "groq", "model": "openai/gpt-oss-120b"}]
        self.cfg = mock.patch.object(store, "config", lambda: cfg)
        self.cfg.start()
        self.calls = []

    def tearDown(self):
        self.cfg.stop()
        llm._exhausted.clear()
        super().tearDown()

    def _post(self, behaviour):
        def post(url, token, body, timeout=180, extra=None):
            self.calls.append((url, token, timeout, body["model"]))
            host = url.split("/")[2]
            act = behaviour.get(host, "ok")
            if act == "down":
                raise urllib.error.URLError("connection refused")
            if act == "timeout":
                raise TimeoutError("timed out")
            if isinstance(act, int):
                raise urllib.error.HTTPError(url, act, "err", {}, io.BytesIO(b"bad key"))
            return {"choices": [{"message": {"content": json.dumps({"from": host})}}], "usage": {"total_tokens": 10}}
        return post

    def test_not_in_the_chain_without_both_secrets(self):
        for env in ({}, {"FREELLMAPI_API_KEY": "k"}, {"FREELLMAPI_BASE_URL": "https://p/v1"},
                    {"FREELLMAPI_BASE_URL": "not a url", "FREELLMAPI_API_KEY": "k"}):
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertNotIn("freellmapi", [e["provider"] for e in llm.allowed("text")], env)

    def test_first_in_text_and_critic_not_vision(self):
        with mock.patch.dict(os.environ, ENV, clear=True):
            self.assertEqual(llm.allowed("text")[0], {"provider": "freellmapi", "model": "auto"})
            self.assertEqual(llm.allowed("critic")[0]["provider"], "freellmapi")
            self.assertNotIn("freellmapi", [e["provider"] for e in llm.allowed("vision")])

    def test_answer_comes_from_the_proxy_when_it_works(self):
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(llm, "_post", self._post({})):
            got = llm.ask_json("Return JSON")
        self.assertEqual(got, {"from": "proxy.example"})
        url, token, timeout, model = self.calls[0]
        self.assertEqual(url, "https://proxy.example/v1/chat/completions")     # trailing slash cleaned
        self.assertEqual((token, timeout, model), ("fl-key", 90, "auto"))
        self.assertEqual(len(self.calls), 1)

    def test_down_or_slow_proxy_falls_through_and_is_skipped_for_the_run(self):
        for act in ("down", "timeout", 401):
            llm._exhausted.clear()
            self.calls.clear()
            with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(llm, "_post", self._post({"proxy.example": act})), \
                    mock.patch.object(llm.time, "sleep", lambda s: None):
                got = llm.ask_json("Return JSON")
                self.assertEqual(got, {"from": "api.groq.com"}, act)
                self.assertEqual([c[0].split("/")[2] for c in self.calls], ["proxy.example", "api.groq.com"], act)
                self.assertIn("freellmapi", llm._exhausted)
                self.calls.clear()
                llm.ask_json("Again")                                     # proxy not tried again this run
                self.assertEqual([c[0].split("/")[2] for c in self.calls], ["api.groq.com"], act)

    def test_server_error_retries_once_then_falls_through_without_blocking(self):
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch.object(llm, "_post", self._post({"proxy.example": 503})), \
                mock.patch.object(llm.time, "sleep", lambda s: None):
            self.assertEqual(llm.ask_json("Return JSON"), {"from": "api.groq.com"})
        self.assertEqual([c[0].split("/")[2] for c in self.calls], ["proxy.example", "proxy.example", "api.groq.com"])
        self.assertNotIn("freellmapi", llm._exhausted)                    # a passing hiccup: try it next time

    def test_full_endpoint_given_as_base_is_accepted(self):
        with mock.patch.dict(os.environ, {**ENV, "FREELLMAPI_BASE_URL": "http://10.0.0.5:3000/v1/chat/completions"}, clear=True), \
                mock.patch.object(llm, "_post", self._post({})):
            llm.ask_json("x")
        self.assertEqual(self.calls[0][0], "http://10.0.0.5:3000/v1/chat/completions")

    def test_plan_accepts_the_proxy_key_as_the_only_credential(self):
        from agents import pipeline
        with mock.patch.dict(os.environ, {"FREELLMAPI_API_KEY": "k"}, clear=True):
            self.assertEqual(pipeline.plan(count=0), [])
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(RuntimeError):
            pipeline.plan(count=0)


class PerMinuteLimitTests(TempState):
    def test_waits_out_a_per_minute_limit_then_retries(self):
        import io
        import urllib.error
        from unittest import mock
        from agents import llm
        calls = {"n": 0}

        def post(url, token, body, timeout=180, extra=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(url, 429, "rate", {}, io.BytesIO(
                    b'{"error":{"message":"Rate limit reached on tokens per minute (TPM). Please try again in 41.5s."}}'))
            return {"choices": [{"message": {"content": '{"ok": 1}'}}]}
        slept = []
        with mock.patch.object(llm, "_post", post), mock.patch.object(llm.time, "sleep", slept.append), \
                mock.patch.object(llm, "_token", lambda p: "k"):
            out = llm._call("groq", "openai/gpt-oss-120b", [{"role": "user", "content": "x"}], 0.0, json_mode=True)
        self.assertIn("ok", out)
        self.assertEqual(slept, [41.5])
