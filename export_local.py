"""Export one industry and city from Scrapeless Google Local to CSV."""

import argparse
import csv
import json
import os
import sys
import tempfile
import time
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

API = "https://api.scrapeless.com/api/v1/scraper"
ACTOR = "scraper.google.search"
FIELDS = (
    "industry", "city", "page_start", "position", "name", "category",
    "address", "rating", "review_count", "place_id", "latitude", "longitude",
)


class ExportError(Exception):
    """An error with a message suitable for the CLI."""


class TaskDeadlineError(ExportError):
    """Scrapeless reported a completed task failure due to a deadline."""


class TaskResultTimeout(ExportError):
    """The results endpoint timed out while retrieving a task."""


def api_error_details(error):
    try:
        body = json.loads(error.read(16384))
    except (OSError, ValueError, HTTPException):
        return None, None
    if not isinstance(body, dict):
        return None, None
    code = body.get("code")
    if type(code) is int and 0 <= code <= 999999999:
        code = str(code)
    if not (isinstance(code, str) and 1 <= len(code) <= 9 and code.isascii() and code.isdecimal()):
        return None, None
    return code, body.get("message")


class RejectRedirects(HTTPRedirectHandler):
    """Keep the API token on the configured host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LocalSearch:
    def __init__(self, token):
        self.token = token
        self.opener = build_opener(RejectRedirects())

    def request(self, path, payload=None):
        headers = {"x-api-token": self.token, "Accept": "application/json"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode("utf-8")
        request = Request(f"{API}/{path}", data=body, headers=headers)
        try:
            with self.opener.open(request, timeout=30) as response:
                status = response.status
                if status == 200 or (status == 201 and payload is not None):
                    return status, json.load(response)
                if status == 201:
                    return status, None
                raise ExportError(f"Unexpected Scrapeless HTTP status {status}.")
        except HTTPError as error:
            with error:
                code, api_message = api_error_details(error)
                status = f"Scrapeless HTTP {error.code}"
                if code is not None:
                    status += f" (business code {code})"
                if error.code == 400 and payload is None:
                    if code == "4" and api_message == "context deadline exceeded":
                        raise TaskDeadlineError(f"{status}. The task exceeded the Scrapeless processing deadline.") from None
                    if code == "100599" and api_message == "request timeout":
                        raise TaskResultTimeout(f"{status}. The task result request timed out.") from None
                bad_request = (
                    "Check the query and location in the request." if payload is not None
                    else "Scrapeless rejected the task result request."
                )
                if code == "20500":
                    bad_request = "Scrapeless reported that scraping failed."
                elif payload is not None and code == "100599" and api_message == "request timeout":
                    bad_request = "The task submission request timed out."
                message = {
                    400: bad_request,
                    401: "Check SCRAPELESS_API_KEY.",
                    403: "Check the key and account access.",
                    429: "Wait before retrying and check your rate limit.",
                }.get(error.code, "Check the API status before retrying.")
                raise ExportError(f"{status}. {message}") from None
        except (OSError, HTTPException):
            raise ExportError("Could not read the Scrapeless API response.") from None
        except ValueError:
            raise ExportError("Scrapeless returned invalid JSON.") from None

    def fetch(self, search_input, on_pending=None):
        status, data = self.request("request", {"actor": ACTOR, "input": search_input})
        if status == 200:
            return data
        task_id = clean_text(data.get("taskId")) if isinstance(data, dict) else ""
        if not task_id:
            raise ExportError("Scrapeless HTTP 201 response lacked a taskId.")
        if on_pending is not None:
            on_pending(task_id)
        return self.poll(task_id)

    def poll(self, task_id):
        path = f"result/{quote(task_id, safe='')}"
        retry_result_timeout = True
        try:
            for attempt in range(10):
                time.sleep(3)
                try:
                    status, data = self.request(path)
                except TaskResultTimeout:
                    if not retry_result_timeout or attempt == 9:
                        raise
                    retry_result_timeout = False
                    continue
                if status == 200:
                    return data
        except (TaskDeadlineError, TaskResultTimeout) as error:
            raise type(error)(f"{error} Existing task ID: {task_id}") from None
        except ExportError as error:
            raise ExportError(f"{error} Existing task ID: {task_id}") from None
        raise ExportError(f"Result is still pending after 10 polls. Existing task ID: {task_id}")


def clean_text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def integer(value, minimum):
    return value if type(value) is int and value >= minimum else None


def number(value, minimum, maximum):
    return value if type(value) in (int, float) and minimum <= value <= maximum else None


def normalize_place(place, industry, city, start):
    if not isinstance(place, dict):
        return None
    name = clean_text(place.get("title"))
    if not name:
        return None

    coordinates = place.get("gps_coordinates")
    latitude = longitude = None
    if isinstance(coordinates, dict):
        latitude = number(coordinates.get("latitude"), -90, 90)
        longitude = number(coordinates.get("longitude"), -180, 180)
        if latitude is None or longitude is None or (latitude, longitude) == (0, 0):
            latitude = longitude = None

    return {
        "industry": industry,
        "city": city,
        "page_start": start,
        "position": integer(place.get("position"), 1),
        "name": name,
        "category": clean_text(place.get("type")),
        "address": clean_text(place.get("address")),
        "rating": number(place.get("rating"), 1, 5),
        "review_count": integer(place.get("reviews"), 0),
        "place_id": clean_text(place.get("place_id")),
        "latitude": latitude,
        "longitude": longitude,
    }


def extract_places(data):
    local = data.get("local_results") if isinstance(data, dict) else None
    places = local.get("places") if isinstance(local, dict) else local
    if not isinstance(places, list):
        raise ExportError("Expected an array in local_results or local_results.places.")
    return places


def name_and_address(row):
    if row["address"]:
        return tuple(
            unicodedata.normalize("NFKC", row[field]).casefold()
            for field in ("name", "address")
        )
    return None


def unique_rows(rows):
    # A name/address can connect an ID-less card to a known place only if the match is unique.
    ids_by_address = defaultdict(set)
    for row in rows:
        fallback = name_and_address(row)
        if row["place_id"] and fallback:
            ids_by_address[fallback].add(row["place_id"])

    seen = set()
    for row in rows:
        fallback = name_and_address(row)
        place_id = row["place_id"]
        matches = ids_by_address.get(fallback)
        if not place_id and matches and len(matches) == 1:
            place_id = next(iter(matches))
        if place_id or fallback:
            key = ("id", place_id) if place_id else ("name_address", fallback)
            if key in seen:
                continue
            seen.add(key)
        yield {**row, "place_id": place_id}


@contextmanager
def atomic_output(path, encoding):
    path.parent.mkdir(parents=True, exist_ok=True)
    output = tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, encoding=encoding, newline="", delete=False
    )
    temporary_path = Path(output.name)
    try:
        with output:
            yield output
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def write_csv(path, rows):
    with atomic_output(path, "utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                field: "'" + value
                if isinstance(value, str) and value.startswith(("=", "+", "-", "@"))
                else value
                for field, value in row.items()
            })


def read_saved_page(path):
    try:
        with path.open(encoding="utf-8-sig") as source:
            return json.load(source)
    except (OSError, ValueError):
        raise ExportError(f"Could not read Local response JSON from {path}.") from None


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--industry", help='business search term, e.g. "coffee shops"')
    parser.add_argument("--city", help="Google canonical city, including region and country")
    parser.add_argument("--country", help="Google country code (default: us)")
    parser.add_argument("--language", help="Google language code (default: en)")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--pages", type=int, help="maximum API pages to fetch (default: 1)")
    source.add_argument("--from-json", type=Path, action="append", help="saved response; repeat in page order")
    source.add_argument("--resume", type=Path, help="resume a live export from its checkpoint file")
    parser.add_argument("--retry-timed-out-page", action="store_true",
                        help="with --resume, submit the saved timed-out page again")
    parser.add_argument("--start", type=int, help="first saved page offset for --from-json (default: 0)")
    parser.add_argument("--output", type=Path, help="destination CSV (default: output/businesses.csv)")
    args = parser.parse_args()
    if args.resume is not None:
        if any(value is not None for value in (
            args.industry, args.city, args.country, args.language, args.output, args.start
        )):
            parser.error("--resume restores the original query and output path")
        return args
    if args.retry_timed_out_page:
        parser.error("--retry-timed-out-page requires --resume")
    args.industry = clean_text(args.industry)
    args.city = clean_text(args.city)
    if not args.industry or not args.city:
        parser.error("--industry and --city must contain text")
    args.country = args.country or "us"
    args.language = args.language or "en"
    args.pages = 1 if args.pages is None else args.pages
    args.output = args.output or Path("output/businesses.csv")
    if args.start is not None and (not args.from_json or args.start < 0 or args.start % 20):
        parser.error("--start requires --from-json and a nonnegative multiple of 20")
    args.start = args.start or 0
    if args.pages < 1:
        parser.error("--pages must be at least 1")
    if args.from_json and any(args.output.resolve() == path.resolve() for path in args.from_json):
        parser.error("--output must differ from the input JSON")
    return args


def api_client():
    token = os.environ.get("SCRAPELESS_API_KEY", "").strip()
    if not token:
        raise ExportError("Set SCRAPELESS_API_KEY or use --from-json for a local run.")
    return LocalSearch(token)


def validate_page(data, industry, city, start):
    places = extract_places(data)
    rows = []
    for place in places:
        row = normalize_place(place, industry, city, start)
        if row is not None:
            rows.append(row)
    if places and not rows:
        raise ExportError(f"Page start {start} returned {len(places)} cards without a valid business name.")
    return {"received": len(places), "rows": rows}


def save_checkpoint(path, state):
    with atomic_output(path, "utf-8") as output:
        json.dump(state, output)


def reset_timed_out_task(path, state, start):
    print(f"Submitting a new task for timed-out page start {start}.", file=sys.stderr, flush=True)
    state["task_id"] = None
    state.pop("task_timed_out", None)
    save_checkpoint(path, state)


@contextmanager
def lock_checkpoint(path):
    # The lock file stays in place while the JSON file is atomically replaced.
    with path.with_suffix(".lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ExportError("Could not lock the checkpoint. Check whether this export is already running.") from None
        yield


def collect_live(client, path, state, retry_timed_out_page=False):
    pages = state["pages"]
    retry_task = state["task_id"] if retry_timed_out_page else None
    while len(pages) < state["max_pages"] and (not pages or pages[-1]["received"]):
        start = len(pages) * 20
        if state.get("task_timed_out"):
            if retry_task != state["task_id"]:
                raise ExportError(
                    f"Page start {start}: Scrapeless HTTP 400 (business code 4). "
                    "This task exceeded the processing deadline. "
                    "Resume with --retry-timed-out-page to submit this page again."
                )
            reset_timed_out_task(path, state, start)
            retry_task = None

        def remember_task(task_id):
            print(f"Page start {start}: existing task ID {task_id}", file=sys.stderr, flush=True)
            state["task_id"] = task_id
            save_checkpoint(path, state)

        try:
            if state["task_id"]:
                data = client.poll(state["task_id"])
            else:
                data = client.fetch({**state["search_input"], "start": start}, remember_task)
            pages.append(validate_page(data, state["industry"], state["city"], start))
            state["task_id"] = None
            save_checkpoint(path, state)
        except (TaskDeadlineError, TaskResultTimeout) as error:
            if isinstance(error, TaskDeadlineError):
                state["task_timed_out"] = True
                save_checkpoint(path, state)
            if retry_task == state["task_id"]:
                reset_timed_out_task(path, state, start)
                retry_task = None
                continue
            raise ExportError(
                f"Page start {start}: {error} Resume with --retry-timed-out-page to submit this page again."
            ) from None
        except ExportError as error:
            raise ExportError(f"Page start {start}: {error}") from None
    return pages


def read_checkpoint(path):
    try:
        with path.open(encoding="utf-8") as source:
            state = json.load(source)
        output = Path(state["output"])
        if (state["version"] != 1 or not output.is_absolute()
                or output.parent.resolve() != path.parent.parent.resolve()):
            raise ValueError
        if type(state["max_pages"]) is not int or state["max_pages"] < 1:
            raise ValueError
        if not isinstance(state["pages"], list) or len(state["pages"]) > state["max_pages"]:
            raise ValueError
        if not all(isinstance(state[key], str) for key in ("industry", "city")):
            raise ValueError
        if not isinstance(state["search_input"], dict):
            raise ValueError
        if state["task_id"] is not None and not clean_text(state["task_id"]):
            raise ValueError
        if state.get("task_timed_out") and not state["task_id"]:
            raise ValueError
        for index, page in enumerate(state["pages"]):
            if type(page["received"]) is not int or not isinstance(page["rows"], list):
                raise ValueError
            if page["received"] < len(page["rows"]) or bool(page["received"]) != bool(page["rows"]):
                raise ValueError
            if not page["received"] and index != len(state["pages"]) - 1:
                raise ValueError
            if any(not isinstance(row, dict) or row.keys() != set(FIELDS)
                   or row["page_start"] != index * 20 for row in page["rows"]):
                raise ValueError
        if state["task_id"] and (len(state["pages"]) == state["max_pages"]
                                 or (state["pages"] and not state["pages"][-1]["received"])):
            raise ValueError
        return state
    except (OSError, ValueError, KeyError, TypeError):
        raise ExportError(f"Could not read a valid export checkpoint from {path}.") from None


def export_pages(path, pages, source):
    received = sum(page["received"] for page in pages)
    rows = [row for page in pages for row in page["rows"]]
    unique = list(unique_rows(rows))
    write_csv(path, unique)
    print(f"Source: {source}")
    print(f"Read {received} cards | skipped {received - len(rows)} invalid | "
          f"removed {len(rows) - len(unique)} duplicates")
    print(f"Wrote {len(unique)} business rows to {path}")


def main():
    args = parse_args()
    checkpoint = args.resume
    client = None
    try:
        if args.from_json:
            pages = [
                validate_page(read_saved_page(path), args.industry, args.city, args.start + index * 20)
                for index, path in enumerate(args.from_json)
            ]
            export_pages(args.output, pages, "saved JSON")
            return 0
        if checkpoint is None:
            client = api_client()
            state = {
                "version": 1, "output": os.path.abspath(args.output), "max_pages": args.pages,
                "industry": args.industry, "city": args.city,
                "search_input": {
                    "q": f"{args.industry} in {args.city}", "location": args.city, "tbm": "lcl",
                    "gl": args.country, "hl": args.language,
                },
                "pages": [], "task_id": None,
            }
            args.output.parent.mkdir(parents=True, exist_ok=True)
            folder = tempfile.mkdtemp(prefix=".google-local-", dir=args.output.parent)
            path = Path(folder).resolve() / "checkpoint.json"
            save_checkpoint(path, state)
            checkpoint = path
        print(f"Checkpoint: {checkpoint}", file=sys.stderr, flush=True)
        with lock_checkpoint(checkpoint):
            state = read_checkpoint(checkpoint)
            output = args.output or Path(state["output"])
            pages = state["pages"]
            if len(pages) < state["max_pages"] and (not pages or pages[-1]["received"]):
                client = client or api_client()
                pages = collect_live(client, checkpoint, state, args.retry_timed_out_page)
            export_pages(output, pages, "Scrapeless Google Local")
    except KeyboardInterrupt:
        message = "Export interrupted."
        if checkpoint is not None:
            message += " Resume with the checkpoint shown above."
        print(message, file=sys.stderr)
        return 130
    except (ExportError, OSError) as error:
        print(f"Export failed. {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
