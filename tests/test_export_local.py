import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import export_local


ROOT = Path(__file__).resolve().parents[1]
CITY = "Austin, Texas, United States"


class ExportTests(unittest.TestCase):
    def test_offline_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "listings.csv"
            run = subprocess.run([
                sys.executable, "export_local.py", "--industry", "coffee shops",
                "--city", CITY, "--from-json", "examples/austin-coffee-shops.json",
                "--output", str(output),
            ], cwd=ROOT, text=True, capture_output=True, check=True)
            self.assertIn("Read 5 cards | skipped 1 invalid | removed 1 duplicates", run.stdout)
            self.assertTrue(output.read_bytes().startswith(b"\xef\xbb\xbf"))
            with output.open(encoding="utf-8-sig", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([row["position"] for row in rows], ["1", "3", "4"])
            self.assertEqual(rows[0]["city"], CITY)
            self.assertEqual(rows[0]["category"], "Coffee shop")
            self.assertEqual(rows[0]["latitude"], "")
            self.assertEqual(rows[2]["rating"], "")
            self.assertEqual(rows[2]["review_count"], "")

    def test_unexpected_response_preserves_existing_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "malformed.json"
            source.write_text('{"local_results": {"places": null}}', encoding="utf-8")
            output = Path(directory) / "listings.csv"
            output.write_text("previous export", encoding="utf-8")
            run = subprocess.run([
                sys.executable, "export_local.py", "--industry", "coffee shops",
                "--city", CITY, "--from-json", str(source), "--output", str(output),
            ], cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(run.returncode, 1)
            self.assertIn("local_results.places", run.stderr)
            self.assertEqual(output.read_text(encoding="utf-8"), "previous export")

    def test_nonempty_page_with_no_valid_cards_preserves_existing_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid-cards.json"
            source.write_text('{"local_results": [null, {}, {"title": 123}]}', encoding="utf-8")
            output = Path(directory) / "listings.csv"
            output.write_text("previous export", encoding="utf-8")
            run = subprocess.run([
                sys.executable, "export_local.py", "--industry", "coffee shops",
                "--city", CITY, "--from-json", str(source), "--output", str(output),
            ], cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(run.returncode, 1)
            self.assertIn("without a valid business name", run.stderr)
            self.assertEqual(output.read_text(encoding="utf-8"), "previous export")

    def test_import_preserves_explicit_first_page_offset(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "listings.csv"
            status, error = self.run_cli(
                "--industry", "coffee shops", "--city", CITY, "--start", "20",
                "--from-json", str(ROOT / "examples" / "austin-coffee-shops.json"),
                "--output", str(output),
            )
            self.assertEqual(status, 0, error)
            with output.open(encoding="utf-8-sig", newline="") as source:
                self.assertEqual({row["page_start"] for row in csv.DictReader(source)}, {"20"})

    def test_cross_page_deduplication_preserves_distinct_locations(self):
        place = {"title": "Juniper", "address": "100 Example Ave"}
        cards = [
            place,
            {**place, "place_id": "id-a"},
            {**place, "address": "100 Example Avenue", "place_id": "id-a"},
            {**place, "address": "200 Example Ave"},
            {"title": "Juniper"},
            {"title": "Juniper"},
        ]
        rows = [
            export_local.normalize_place(card, "coffee shops", CITY, index * 20)
            for index, card in enumerate(cards)
        ]
        unique = list(export_local.unique_rows(rows))
        self.assertEqual([row["page_start"] for row in unique], [0, 60, 80, 100])
        self.assertEqual(unique[0]["place_id"], "id-a")

    def test_conflicting_ids_remain_distinct(self):
        cards = [
            {"title": "Juniper", "address": "100 Example Ave", "place_id": place_id}
            for place_id in ("id-a", "id-b", "")
        ]
        rows = [export_local.normalize_place(card, "coffee shops", CITY, 0) for card in cards]
        self.assertEqual([r["place_id"] for r in export_local.unique_rows(rows)], ["id-a", "id-b", ""])

    def test_no_match_yields_header_only(self):
        self.assertEqual(export_local.extract_places({"local_results": {"places": []}}), [])
        self.assertEqual(export_local.extract_places({"local_results": []}), [])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.csv"
            export_local.write_csv(path, [])
            with path.open(encoding="utf-8-sig", newline="") as file:
                self.assertEqual(list(csv.reader(file)), [list(export_local.FIELDS)])

    def test_accepts_direct_local_results_array(self):
        cards = [{"title": "Juniper", "address": "100 Example Ave"}]
        self.assertEqual(export_local.extract_places({"local_results": cards}), cards)

    def test_csv_treats_formula_like_text_as_text(self):
        row = export_local.normalize_place(
            {"title": "=1+1", "gps_coordinates": {"latitude": 30.2, "longitude": -97.7}},
            "coffee shops", CITY, 0,
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "formula.csv"
            export_local.write_csv(path, [row])
            with path.open(encoding="utf-8-sig", newline="") as file:
                saved = next(csv.DictReader(file))
        self.assertEqual(saved["name"], "'=1+1")
        self.assertEqual(saved["longitude"], "-97.7")

    @patch.dict(os.environ, {"SCRAPELESS_API_KEY": "test-only"})
    @patch.object(export_local.LocalSearch, "fetch")
    def test_pagination_increments_by_twenty_and_stops_at_empty(self, fetch):
        fetch.side_effect = [
            {"local_results": {"places": [{"title": "Juniper"}]}},
            {"local_results": {"places": []}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "listings.csv"
            self.assertEqual(self.run_cli(
                "--industry", "coffee shops", "--city", CITY, "--pages", "3", "--output", str(output),
            )[0], 0)
        request = {
            "q": f"coffee shops in {CITY}", "location": CITY, "gl": "us",
            "hl": "en", "tbm": "lcl", "start": 0,
        }
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [
            request, {**request, "start": 20},
        ])

    def run_cli(self, *options):
        stderr = io.StringIO()
        with patch.object(sys, "argv", ["export_local.py", *options]), \
                patch.object(sys, "stdout", io.StringIO()), patch.object(sys, "stderr", stderr):
            return export_local.main(), stderr.getvalue()

    @patch.dict(os.environ, {"SCRAPELESS_API_KEY": "test-only"})
    @patch.object(export_local.LocalSearch, "fetch")
    def test_resume_keeps_prior_page_and_offset_after_rate_limit(self, fetch):
        fetch.side_effect = [
            {"local_results": [{"title": "First branch"}]},
            export_local.ExportError("HTTP 429"),
            {"local_results": [{"title": "Second branch"}]},
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "listings.csv"
            output.write_text("previous export", encoding="utf-8")
            status, error = self.run_cli(
                "--industry", "coffee shops", "--city", CITY, "--pages", "2", "--output", str(output),
            )
            self.assertEqual(status, 1)
            self.assertIn("Page start 20", error)
            self.assertEqual(output.read_text(encoding="utf-8"), "previous export")
            checkpoint, = Path(directory).glob(".google-local-*/checkpoint.json")
            self.assertEqual(self.run_cli("--resume", str(checkpoint))[0], 0)
            with output.open(encoding="utf-8-sig", newline="") as source:
                rows = list(csv.DictReader(source))
        self.assertEqual([(row["name"], row["page_start"]) for row in rows], [
            ("First branch", "0"), ("Second branch", "20"),
        ])
        self.assertEqual([call.args[0]["start"] for call in fetch.call_args_list], [0, 20, 20])

    @patch.dict(os.environ, {"SCRAPELESS_API_KEY": "test-only"})
    @patch("export_local.time.sleep")
    @patch.object(export_local.LocalSearch, "request")
    def test_interrupt_persists_task_and_resume_polls_without_submitting_again(self, request, sleep):
        request.side_effect = [(201, {"taskId": "test-task"}), (200, {"local_results": [{"title": "Juniper"}]})]
        sleep.side_effect = [KeyboardInterrupt, None]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "listings.csv"
            status, error = self.run_cli(
                "--industry", "coffee shops", "--city", CITY, "--output", str(output),
            )
            self.assertEqual(status, 130)
            self.assertIn("existing task ID test-task", error)
            self.assertFalse(output.exists())
            checkpoint, = Path(directory).glob(".google-local-*/checkpoint.json")
            self.assertEqual(json.loads(checkpoint.read_text())["task_id"], "test-task")
            self.assertEqual(self.run_cli("--resume", str(checkpoint))[0], 0)
            self.assertTrue(output.exists())
        self.assertEqual([call.args[0] for call in request.call_args_list], ["request", "result/test-task"])

    @patch("export_local.time.sleep")
    def test_polling_reuses_the_existing_task(self, sleep):
        client = export_local.LocalSearch("test-only")
        result = {"local_results": {"places": []}}
        with patch.object(client, "request", side_effect=[
            (201, {"taskId": "task-123"}), (201, None), (200, result),
        ]) as request:
            self.assertEqual(client.fetch({"tbm": "lcl"}), result)
        self.assertEqual([call.args[0] for call in request.call_args_list], [
            "request", "result/task-123", "result/task-123",
        ])
        self.assertEqual(sleep.call_count, 2)

    @patch("export_local.time.sleep")
    def test_polling_timeout_keeps_the_existing_task_id(self, _sleep):
        client = export_local.LocalSearch("test-only")
        with patch.object(client, "request", side_effect=[
            (201, {"taskId": "task-123"}), *[(201, None)] * 10,
        ]) as request:
            with self.assertRaisesRegex(export_local.ExportError, "Existing task ID: task-123"):
                client.fetch({"tbm": "lcl"})
        self.assertEqual(request.call_count, 11)

    @patch("export_local.time.sleep")
    def test_poll_error_reports_business_code_and_keeps_task_id(self, _sleep):
        client = export_local.LocalSearch("test-only")
        response = io.BytesIO(b'{"code":20500,"message":"scraping failed","url":"https://example.test/?token=private"}')
        error = HTTPError("https://example.test", 400, "Bad Request", {}, response)
        with patch.object(client.opener, "open", side_effect=error):
            with self.assertRaises(export_local.ExportError) as caught:
                client.poll("test-task")
        self.assertEqual(str(caught.exception),
                         "Scrapeless HTTP 400 (business code 20500). Scrapeless reported that scraping failed. "
                         "Existing task ID: test-task")
        self.assertTrue(response.closed)

    @patch.dict(os.environ, {"SCRAPELESS_API_KEY": "test-only"})
    @patch("export_local.time.sleep")
    @patch.object(export_local.LocalSearch, "request")
    def test_terminal_deadline_requires_explicit_retry_and_keeps_completed_pages(self, request, _sleep):
        request.side_effect = [
            (200, {"local_results": [{"title": "First branch"}]}),
            (201, {"taskId": "timed-out-task"}),
            export_local.TaskDeadlineError("Scrapeless HTTP 400 (business code 4)."),
            (200, {"local_results": [{"title": "Second branch"}]}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "listings.csv"
            output.write_text("previous export", encoding="utf-8")
            status, error = self.run_cli(
                "--industry", "coffee shops", "--city", CITY, "--pages", "2", "--output", str(output),
            )
            self.assertEqual(status, 1)
            self.assertIn("--retry-timed-out-page", error)
            self.assertEqual(output.read_text(encoding="utf-8"), "previous export")
            checkpoint, = Path(directory).glob(".google-local-*/checkpoint.json")
            state = json.loads(checkpoint.read_text())
            self.assertTrue(state["task_timed_out"])
            self.assertEqual(state["task_id"], "timed-out-task")
            self.assertEqual(self.run_cli("--resume", str(checkpoint))[0], 1)
            self.assertEqual(request.call_count, 3)
            self.assertEqual(self.run_cli("--resume", str(checkpoint), "--retry-timed-out-page")[0], 0)
            with output.open(encoding="utf-8-sig", newline="") as source:
                self.assertEqual([row["page_start"] for row in csv.DictReader(source)], ["0", "20"])
        self.assertEqual([call.args[0] for call in request.call_args_list], [
            "request", "request", "result/timed-out-task", "request",
        ])
        self.assertEqual([call.args[1]["input"]["start"] for call in request.call_args_list if call.args[0] == "request"],
                         [0, 20, 20])

    @patch("export_local.time.sleep")
    def test_poll_recognizes_service_deadline_from_http_body(self, _sleep):
        client = export_local.LocalSearch("test-only")
        error = HTTPError("https://example.test", 400, "Bad Request", {},
                          io.BytesIO(b'{"code":4,"message":"context deadline exceeded"}'))
        with patch.object(client.opener, "open", side_effect=error):
            with self.assertRaisesRegex(export_local.TaskDeadlineError, "business code 4.*Existing task ID: test-task"):
                client.poll("test-task")

    @patch("export_local.time.sleep")
    def test_poll_retries_result_timeout_once_on_the_same_task(self, _sleep):
        client = export_local.LocalSearch("test-only")
        body = b'{"code":100599,"message":"request timeout"}'
        timeout_errors = [
            HTTPError("https://example.test", 400, "Bad Request", {}, io.BytesIO(body))
            for _ in range(2)
        ]
        with patch.object(client.opener, "open", side_effect=timeout_errors) as opener:
            with self.assertRaisesRegex(export_local.TaskResultTimeout, "business code 100599.*Existing task ID"):
                client.poll("test-task")
        self.assertEqual([call.args[0].full_url for call in opener.call_args_list],
                         [f"{export_local.API}/result/test-task"] * 2)

    def test_submission_timeout_reports_business_code_without_resubmitting(self):
        client = export_local.LocalSearch("test-only")
        error = HTTPError("https://example.test", 400, "Bad Request", {},
                          io.BytesIO(b'{"code":100599,"message":"request timeout"}'))
        with patch.object(client.opener, "open", side_effect=error) as opener:
            with self.assertRaisesRegex(export_local.ExportError, "100599.*submission request timed out"):
                client.fetch({"tbm": "lcl"})
        opener.assert_called_once()


if __name__ == "__main__":
    unittest.main()
