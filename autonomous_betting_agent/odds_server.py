"""Private, read-only loopback API. Never runs as part of Streamlit.

Set ABA_ODDS_TOKEN to at least 32 random printable ASCII characters (no spaces).
Run python -m autonomous_betting_agent.odds_server [--port 8717]
    [--file PATH --format football_data|odds_json|quotes_csv] [--archive DIRECTORY]
    Add --capture to save a private snapshot and exit without starting HTTP.

Use HTTP on 127.0.0.1 only. Every request needs Host: 127.0.0.1:<port> and by default
Authorization: Bearer <token>. Browser Origins and chunked uploads are refused.
For /v4/ only, the same local token may instead go in x-api-key.
Never expose or proxy this service. It does not provide TLS or user isolation.

GET /health returns only service status and whether a file was configured.
POST /v1/compare/{format} compares the raw request body (Content-Length
1–2,000,000 bytes) without changing or requiring a configured file.
The following GETs re-read one regular file (no symlinks) on every call. Missing configuration
returns 404 and unreadable or invalid snapshots return 503, never cached data.
* /v1/odds returns the comparison. Optional sport_key, event_id and market
  query parameters combine by exact, case-sensitive AND. Only matching markets
  are retained. Filtered responses omit file-wide totals and exclusions.
* /v1/sports returns distinct {sport_key, sport_title} pairs under sports.
* /v1/events returns fixture metadata under events, without prices.
* /v4/sports and selected odds, events and history paths project ABA research data.
  A historical request only reads the archive, never the current file.
"""

from __future__ import annotations

import argparse
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import stat
from socketserver import ThreadingTCPServer
from threading import BoundedSemaphore
from urllib.parse import parse_qsl

HOST = "127.0.0.1"
FORMATS = ("football_data", "odds_json", "quotes_csv")
LIMIT = 2_000_000
WORKERS = 4


class OddsServer(ThreadingTCPServer):
    """Bind only after the local operator has supplied credentials."""

    daemon_threads = True

    def __init__(self, port=8717, *, file=None, format=None, archive=None, comparator=None):
        token = os.environ.get("ABA_ODDS_TOKEN", "")
        if not re.fullmatch(r"[!-~]{32,4096}", token):
            raise ValueError("Set ABA_ODDS_TOKEN to 32–4096 printable ASCII characters without spaces.")
        if (file is None) != (format is None) or (format is not None and format not in FORMATS):
            raise ValueError("Supply --file and a supported --format together.")
        if not 0 <= port <= 65535:
            raise ValueError("Invalid port.")
        if comparator is None:
            from .aba_odds import compare_odds
            comparator = compare_odds
        self.compare = comparator
        self.snapshot = Path(file).absolute() if file is not None else None
        self.archive = Path(archive).absolute() if archive is not None else None
        self.format = format
        self.authorization = b"Bearer " + token.encode("ascii")
        self.slots = BoundedSemaphore(WORKERS)
        super().__init__((HOST, port), _Handler)
        self.expected_host = f"{HOST}:{self.server_address[1]}"

    def process_request(self, request, client_address):
        # Limit threads before spawning, including clients that never send headers.
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # The default traceback may contain request data or a private filename.
        pass


def _filters(query):
    pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3, errors="strict")
    filters = dict(pairs)
    if (len(pairs) != len(filters) or filters.keys() - {"sport_key", "event_id", "market"}
            or re.search(r"%(?![a-fA-F0-9]{2})", query)
            or any(not v or v != v.strip() or not v.isprintable() for v in filters.values())):
        raise ValueError
    return filters


def _view(report, path, filters):
    if path == "/v1/odds" and not filters:
        return report
    meta = {k: report[k] for k in ("schema", "as_of_utc", "source", "research_only", "actionable")}
    events = report["events"]
    if path == "/v1/sports":
        sports = sorted({(e["sport_key"], e["sport_title"]) for e in events})
        return dict(meta, sports=[dict(sport_key=key, sport_title=title) for key, title in sports])
    if path == "/v1/events":
        fields = ("id", "sport_key", "sport_title", "home_team", "away_team", "commence_time")
        return dict(meta, events=[{k: e[k] for k in fields} for e in events])
    selected = []
    for event in events:
        if "sport_key" in filters and event["sport_key"] != filters["sport_key"]:
            continue
        if "event_id" in filters and event["id"] != filters["event_id"]:
            continue
        markets = event["markets"]
        if "market" in filters:
            markets = [m for m in markets if m["key"] == filters["market"]]
            if not markets:
                continue
        selected.append(dict(event, markets=markets))
    return dict(meta, events=selected)


class _Handler(BaseHTTPRequestHandler):
    timeout = 5

    def log_message(self, *args):
        pass

    def _send(self, code, payload):
        data = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("ascii")
        self.close_connection = True
        self.send_response_only(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        if getattr(self, "path", "").startswith("/v4/"):
            self.send_header("X-ABA-Research-Only", "true")
        if code == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_error(self, code, message=None, explain=None):
        # Do not echo malformed targets, client headers or parser errors.
        self._send(code, {"error": HTTPStatus(code).phrase})

    def parse_request(self):
        if not super().parse_request():
            return False
        h = self.headers
        auth = h.get_all("Authorization", [])
        keys = h.get_all("X-API-Key", [])
        if keys:
            if auth or not self.path.startswith("/v4/") or len(keys) != 1:
                self.send_error(401)
                return False
            auth = ["Bearer " + keys[0]]
        if self.request_version not in {"HTTP/1.0", "HTTP/1.1"} or h.defects:
            self.send_error(400)
        elif h.get_all("Host") != [self.server.expected_host] or "Origin" in h:
            self.send_error(403)
        elif len(auth) != 1 or not hmac.compare_digest(auth[0].encode("latin-1"), self.server.authorization):
            self.send_error(401)
        elif any(k in h for k in ("Transfer-Encoding", "Expect", "Content-Encoding")):
            self.send_error(400)
        elif sum(len(k) + len(v) for k, v in h.items()) > 8192:
            self.send_error(431)
        elif len(self.path) > 2048 or "#" in self.path or self.requestline.split()[1] != self.path:
            self.send_error(400)
        elif self.command not in {"GET", "POST"}:
            self.send_error(405)
        else:
            return True
        return False

    def _compare(self, data, fmt, *, path=None, filters=None):
        try:
            report = self.server.compare(data, fmt)
        except ValueError:
            return self.send_error(503 if path else 422)
        except Exception:
            # No private payload, filename or parser diagnostics on the wire.
            return self.send_error(500)
        try:
            self._send(200, _view(report, path, filters) if path else report)
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            self.send_error(500)

    def do_POST(self):
        routes = {f"/v1/compare/{fmt}": fmt for fmt in FORMATS}
        if self.path not in routes:
            return self.send_error(404)
        lengths = self.headers.get_all("Content-Length", [])
        if not lengths:
            return self.send_error(411)
        if len(lengths) != 1 or not re.fullmatch(r"[1-9][0-9]*", lengths[0]):
            return self.send_error(400)
        if len(lengths[0]) > len(str(LIMIT)) or int(lengths[0]) > LIMIT:
            return self.send_error(413)
        size = int(lengths[0])
        body = self.rfile.read(size)
        if len(body) != size:
            return self.send_error(400)
        self._compare(body, routes[self.path])

    def do_GET(self):
        if self.headers.get_all("Content-Length", []) not in ([], ["0"]):
            return self.send_error(400)
        snapshot = self.server.snapshot
        if self.path == "/health":
            return self._send(200, {"ok": True, "snapshot_configured": snapshot is not None})
        path, separator, query = self.path.partition("?")
        if path.startswith("/v4/"):
            if separator and not query:
                return self.send_error(400)
            return self._v4(path, query)
        if path not in {"/v1/odds", "/v1/events", "/v1/sports"}:
            return self.send_error(404)
        if separator and (path != "/v1/odds" or not query):
            return self.send_error(400)
        try:
            filters = _filters(query)
        except ValueError:
            return self.send_error(400)
        if snapshot is None:
            return self.send_error(404)
        try:
            data = _read_file(snapshot)
        except (ValueError, OSError):
            return self.send_error(503)
        self._compare(data, self.server.format, path=path, filters=filters)

    def _v4(self, path, query):
        from .odds_v4 import UnknownRoute, parse_query, render_query

        try:
            operation = parse_query(path, query)
        except UnknownRoute:
            return self.send_error(404)
        except (ValueError, OverflowError):
            return self.send_error(400)
        history = None
        try:
            if operation.captured_by is not None:
                if self.server.archive is None:
                    return self.send_error(404)
                from .odds_archive import load_snapshot
                try:
                    history = load_snapshot(self.server.archive, operation.captured_by)
                except LookupError:
                    return self.send_error(404)
                report = history["data"]
            else:
                if self.server.snapshot is None:
                    return self.send_error(404)
                report = self.server.compare(_read_file(self.server.snapshot), self.server.format)
            data = render_query(operation, report, history)
        except UnknownRoute:
            return self.send_error(404)
        except (ValueError, OSError, OverflowError):
            return self.send_error(503)
        except Exception:
            return self.send_error(500)
        self._send(200, data)


def _read_file(snapshot: Path) -> bytes:
    # Check the descriptor too, including a FIFO swapped in between requests.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if snapshot.is_symlink():
        raise ValueError
    with os.fdopen(os.open(snapshot, flags), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError
        data = source.read(LIMIT + 1)
    if not 0 < len(data) <= LIMIT:
        raise ValueError
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description="ABA private loopback odds comparison", allow_abbrev=False)
    parser.add_argument("--port", type=int, default=8717)
    parser.add_argument("--format", choices=FORMATS)
    parser.add_argument("--file", type=Path)
    parser.add_argument("--archive", type=Path, help="Private directory for local historical snapshots")
    parser.add_argument("--capture", action="store_true", help="Save the authorized file once and exit")
    args = parser.parse_args(argv)
    if args.capture:
        if not args.file or not args.format or not args.archive:
            parser.error("--capture requires --file, --format and --archive.")
        from .odds_archive import capture_snapshot
        try:
            receipt = capture_snapshot(args.archive, _read_file(args.file), args.format)
        except (ValueError, OSError, OverflowError):
            parser.error("Could not save a valid private snapshot.")
        print(json.dumps({"timestamp": receipt["timestamp"], "digest": receipt["digest"],
                          "events": len(receipt["data"]["events"])}))
        return
    del args.capture
    try:
        server = OddsServer(**vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    except OSError:
        parser.error("Could not bind the local odds service.")
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
