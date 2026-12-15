import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import update_radar as radar


FEED = """<feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>https://arxiv.org/abs/2601.00001</id><title>Paper A</title>
<summary>Abstract A</summary><published>2026-01-02T00:00:00Z</published></entry>
<entry><id>https://arxiv.org/abs/2601.00002</id><title>Paper B</title>
<summary>Abstract B</summary><published>2026-01-01T00:00:00Z</published></entry>
</feed>"""
WARNING = "::warning title=Research Radar translation incomplete::"


def response(text):
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": text}}]}).encode())


class RadarTest(unittest.TestCase):
    def run_update(self, *, responses=(), key="test-key", feed=FEED):
        env = {"GITHUB_ACTIONS": "true"}
        if key:
            env["OPENAI_API_KEY"] = key
        stdout, stderr = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "data" / "papers.json"
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(radar, "OUT_PATH", out),
                  patch.object(radar, "fetch_arxiv", return_value=feed),
                  patch.object(radar.time, "sleep"),
                  patch.object(radar.urllib.request, "urlopen", side_effect=responses) as api,
                  contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr)):
                radar.main()
            return json.loads(out.read_text()), stdout.getvalue(), stderr.getvalue(), api.call_count

    def test_no_key_is_intentional_abstract_only(self):
        data, stdout, _, calls = self.run_update(key=None)
        self.assertEqual((data["count"], data["generated_by"], calls), (2, "abstract", 0))
        self.assertNotIn(WARNING, stdout)

    def test_401_reports_once_and_keeps_feed_without_retrying(self):
        failure = HTTPError("https://example.test", 401, "rejected", None, None)
        data, stdout, stderr, calls = self.run_update(responses=[failure])
        self.assertEqual((data["count"], data["generated_by"], calls), (2, "abstract", 1))
        self.assertEqual([p["summary"] for p in data["papers"]], ["Abstract A", "Abstract B"])
        self.assertEqual(stdout.count(WARNING), 1)
        self.assertIn("0/2", stdout)
        self.assertIn("HTTP 401", stderr)

    def test_malformed_responses_do_not_count_as_translations(self):
        data, stdout, _, calls = self.run_update(responses=[
            response("not JSON"), response('{"en": null, "zh": "   "}')])
        self.assertEqual((data["generated_by"], calls), ("abstract", 2))
        self.assertIn("0/2", stdout)

    def test_partial_translation_keeps_valid_english(self):
        data, stdout, _, calls = self.run_update(responses=[
            response('{"en": "Summary A", "zh": null}'),
            response('{"en": null, "zh": "中文摘要"}')])
        self.assertEqual((data["generated_by"], calls), ("ai", 2))
        self.assertEqual([p["summary"] for p in data["papers"]], ["Summary A", "Abstract B"])
        self.assertEqual(data["papers"][1]["summary_zh"], "中文摘要")
        self.assertIn("1/2", stdout)

    def test_full_translation_has_no_warning(self):
        data, stdout, _, calls = self.run_update(responses=[
            response('{"en": "Summary A", "zh": "摘要 A"}'),
            response('{"en": "Summary B", "zh": "摘要 B"}')])
        self.assertEqual((data["generated_by"], calls), ("ai", 2))
        self.assertNotIn(WARNING, stdout)

    def test_empty_feed_does_not_warn_about_translation(self):
        data, stdout, _, calls = self.run_update(feed="<feed/>")
        self.assertEqual((data["count"], data["generated_by"], calls), (0, "abstract", 0))
        self.assertNotIn(WARNING, stdout)


if __name__ == "__main__":
    unittest.main()
