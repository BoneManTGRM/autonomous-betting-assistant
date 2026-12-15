"""Exercise real IPv4 loopback sockets without calling an odds provider."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
import json
import secrets
import socket
import threading

import pytest

from autonomous_betting_agent import odds_server as api


@pytest.fixture
def auth(monkeypatch):
    token = secrets.token_hex(24)
    monkeypatch.setenv("ABA_ODDS_TOKEN", token)
    return "Bearer " + token


def compare(data, format):
    if data.startswith(b"private"):
        raise ValueError(data.decode())
    events = [dict(sport_key="soccer_test", sport_title="Test", id=key,
                   home_team="A", away_team="B", commence_time="2099-01-01T11:00:00Z",
                   markets=[{"key": "h2h"}, {"key": "totals"}])
              for key in data.decode().split(",")]
    return dict(schema="aba-odds-v1", as_of_utc="2026-01-01T00:00:00Z", source=format,
                research_only=True, actionable=False, events=events, exclusions={"x": 1})


@contextmanager
def local(comparator=compare, **options):
    with api.OddsServer(0, comparator=comparator, **options) as server:
        host, port = server.server_address
        assert host == "127.0.0.1"
        worker = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        worker.start()
        try:
            yield port
        finally:
            server.shutdown()
            worker.join(timeout=2)
            assert not worker.is_alive()


def request(port, path, auth, *, status=200, method="GET", data=None, headers=None):
    client = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        fields = {"Authorization": auth} if auth is not None else {}
        client.request(method, path, body=data, headers={**fields, **(headers or {})})
        response = client.getresponse()
        assert response.status == status
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("Access-Control-Allow-Origin") is None
        assert response.getheader("Connection") == "close"
        return json.loads(response.read())
    finally:
        client.close()


@pytest.mark.parametrize("token", ["", "x" * 31, "x " * 20, "ñ" * 32])
def test_refuses_missing_or_unsafe_token_without_echo(monkeypatch, capsys, token):
    monkeypatch.setenv("ABA_ODDS_TOKEN", token)
    with pytest.raises(SystemExit):
        api.main(["--port", "0"])
    err = capsys.readouterr().err
    assert "ABA_ODDS_TOKEN" in err
    assert not token or token not in err


def test_requires_explicit_file_format_pair(auth, tmp_path):
    for args in ({"file": tmp_path}, {"format": "odds_json"}, {"format": "other", "file": tmp_path}):
        with pytest.raises(ValueError):
            api.OddsServer(0, comparator=compare, **args)


def test_denies_browser_requests_bad_auth_wrong_host_and_writes(auth, capsys):
    with local() as port:
        assert request(port, "/health", auth) == {"ok": True, "snapshot_configured": False}
        request(port, "/health", None, status=401)
        request(port, "/health", auth + "extra", status=401)
        request(port, "/health", auth, headers={"Host": f"localhost:{port}"}, status=403)
        request(port, "/health", auth, headers={"Origin": "null"}, status=403)
        request(port, "/v1/odds", auth, method="DELETE", status=405)
        request(port, "/v1/compare/odds_json", auth, method="OPTIONS", status=405)
        request(port, "/v1/odds", auth, status=404)
        error = request(port, "/request-private", auth, status=404)
        assert "request-private" not in str(error)
    assert capsys.readouterr() == ("", "")


def test_post_raw_bytes_supported_formats_limits_and_no_logs(auth, capsys):
    seen = []

    def probe(data, format):
        seen.append((len(data), format))
        assert data.startswith(b"\xff")
        return compare(b"one", format)

    with local(probe) as port:
        for fmt in api.FORMATS:
            report = request(port, "/v1/compare/" + fmt, auth, method="POST", data=b"\xff" * api.LIMIT)
            assert report == compare(b"one", fmt)
        request(port, "/v1/compare/quotes_csv", auth, method="POST", data=b"", status=400)
        request(port, "/v1/compare/quotes_csv", auth, method="POST",
                headers={"Content-Length": str(api.LIMIT + 1)}, status=413)
        request(port, "/v1/compare/other", auth, method="POST", status=404)
        assert seen == [(api.LIMIT, fmt) for fmt in api.FORMATS]
    with local() as port:
        error = request(port, "/v1/compare/odds_json", auth, method="POST",
                        data=b"private-contents", status=422)
        assert "private" not in str(error)
    assert capsys.readouterr() == ("", "")


def test_fresh_snapshot_exact_filters_metadata_and_post_isolation(auth, tmp_path):
    path = tmp_path / "private.csv"
    path.write_bytes(b"one,two")
    with local(file=path, format="quotes_csv") as port:
        get = lambda url: request(port, "/v1/" + url, auth)
        assert get("odds") == compare(path.read_bytes(), "quotes_csv")
        assert get("sports")["sports"] == [{"sport_key": "soccer_test", "sport_title": "Test"}]
        metadata = get("events")["events"]
        assert [r["id"] for r in metadata] == ["one", "two"]
        assert all("markets" not in r for r in metadata)
        result = get("odds?event_id=two&market=h2h&sport_key=soccer_test")
        assert result["events"] == [dict(metadata[1], markets=[{"key": "h2h"}])]
        assert "exclusions" not in result and result["actionable"] is False
        for key in ("event_id=One", "market=spreads", "sport_key=soccer", "event_id=tw"):
            assert get("odds?" + key)["events"] == []
        for query in ("file=private", "market=", "event_id=one&event_id=two", "event_id=%GG", "event_id=%00"):
            request(port, "/v1/odds?" + query, auth, status=400)
        request(port, "/v1/events?event_id=two", auth, status=400)
        request(port, "/v1/compare/football_data", auth, method="POST", data=b"new")
        assert path.read_bytes() == b"one,two" and get("events")["events"] == metadata
        path.write_bytes(b"changed")
        assert get("odds")["events"][0]["id"] == "changed"
        for data in (b"private contents", b"", b"x" * (api.LIMIT + 1)):
            path.write_bytes(data)
            assert "private" not in str(request(port, "/v1/odds", auth, status=503))
        path.unlink()
        request(port, "/v1/sports", auth, status=503)


def test_duplicate_headers_and_ambiguous_post_framing_never_reach_parser(auth):
    seen = []
    with local(lambda *args: seen.append(args)) as port:
        host = f"Host: 127.0.0.1:{port}"
        bearer = f"Authorization: {auth}"
        for extra, expected in [
            ("", 411), ("Content-Length: 2", 400), ("Content-Length: 1\r\nContent-Length: 1", 400),
            ("Content-Length: +1", 400), ("Transfer-Encoding: chunked", 400),
            ("Content-Encoding: gzip", 400), ("Expect: 100-continue", 400), (host, 403), (bearer, 401),
        ]:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                head = f"POST /v1/compare/odds_json HTTP/1.1\r\n{host}\r\n{bearer}\r\n{extra}\r\n\r\n"
                sock.sendall(head.encode())
                sock.shutdown(socket.SHUT_WR)
                assert int(sock.recv(128).split()[1]) == expected
    assert not seen


def test_busy_server_bounds_concurrent_comparisons(auth):
    ready = threading.Barrier(api.WORKERS + 1, timeout=5)
    release = threading.Event()

    def wait(data, format):
        ready.wait()
        release.wait(timeout=5)
        return compare(data, format)

    with local(wait) as port, ThreadPoolExecutor(max_workers=api.WORKERS) as pool:
        work = [pool.submit(request, port, "/v1/compare/quotes_csv", auth, method="POST", data=b"test")
                for _ in range(api.WORKERS)]
        try:
            ready.wait()
            with pytest.raises((OSError, HTTPException)):
                request(port, "/health", auth)
        finally:
            release.set()
        assert all(job.result()["research_only"] for job in work)


def test_refuses_replaced_symlink(auth, tmp_path):
    original, other = tmp_path / "configured", tmp_path / "other"
    original.write_bytes(b"one")
    other.write_bytes(b"two")
    with local(file=original, format="quotes_csv") as port:
        assert request(port, "/v1/odds", auth)["events"][0]["id"] == "one"
        original.unlink()
        try:
            original.symlink_to(other)
        except OSError:
            pytest.skip("OS does not permit temporary symlinks")
        request(port, "/v1/odds", auth, status=503)


def test_comparison_exception_and_non_json_results_fail_privately(auth, capsys):
    def fail(data, format):
        if data == b"nan":
            return {"value": float("nan")}
        raise RuntimeError("private details")

    with local(fail) as port:
        for data in (b"nan", b"other"):
            error = request(port, "/v1/compare/quotes_csv", auth, method="POST", data=data, status=500)
            assert "private" not in str(error)
    assert capsys.readouterr() == ("", "")


def test_real_snapshot_and_post_share_engine_without_reusing_old_prices(auth, tmp_path):
    snapshot = tmp_path / "fixtures.csv"
    data = (b"Div,Date,Time,HomeTeam,AwayTeam,B365H,B365D,B365A\n"
            b"E0,01/02/2099,15:00,East,West,2,3,4\n")
    snapshot.write_bytes(data)
    with local(comparator=None, file=snapshot, format="football_data") as port:
        original = request(port, "/v1/odds", auth)
        assert not original["actionable"] and original["research_only"]
        assert original["events"][0]["markets"][0]["timing"] == "undated"
        snapshot.write_bytes(b"bad input")
        request(port, "/v1/odds", auth, status=503)
        post = request(port, "/v1/compare/football_data", auth, method="POST", data=data)
        assert original["events"] == post["events"]
        request(port, "/v1/odds", auth, status=503)
        snapshot.write_bytes(data.replace(b"2,3,4", b"3,3,4"))
        assert request(port, "/v1/odds", auth)["events"] != original["events"]


def _quotes(*, price="1.80", sport="basketball_nba", fixture="a", stamp=""):
    from autonomous_betting_agent.odds_import import CSV_HEADER
    return (CSV_HEADER + "".join(
        f"{fixture},{sport},League,2099-01-01T12:00Z,North,South,{book},h2h,{side},,{p},{stamp}\n"
        for book, prices in [("Example A", (price, "2.10")), ("Example B", ("2.25", "1.70"))]
        for side, p in zip(("North", "South"), prices)
    )).encode()


def test_v4_file_reference_ladder_and_exact_quote(auth, tmp_path):
    from autonomous_betting_agent.fresh_odds_slate_builder import build_slate_rows_from_payload
    from autonomous_betting_agent.live_odds import summarize_event

    file = tmp_path / "source.csv"
    file.write_bytes(_quotes())
    with local(comparator=None, file=file, format="quotes_csv") as port:
        # A client may use the local key in exactly one authentication header.
        assert request(port, "/v4/sports/", None, headers={"x-api-key": auth[7:]}) == [
            {"key": "basketball_nba", "title": "League"}]
        root = "/v4/sports/basketball_nba"
        event, = request(port, root + "/events/?eventIds=a", auth)
        assert "bookmakers" not in event and event["id"] == "a"
        assert event["research_only"] and not event["actionable"]
        both, = request(port, root + "/odds/?markets=h2h,spreads", auth)
        assert len(both["bookmakers"]) == 2
        assert not build_slate_rows_from_payload("The Odds API", [both])
        assert summarize_event(both) is None
        price = request(port, root + "/events/a/odds?bookmakers=examplea", auth)
        book, = price["bookmakers"]
        assert book["title"] == "Example A" and "last_update" not in book
        assert book["markets"][0]["outcomes"] == [
            {"name": "North", "price": 1.8}, {"name": "South", "price": 2.1}]
        american, = request(port, root + "/odds?bookmakers=examplea&dateFormat=unix&oddsFormat=american", auth)
        assert isinstance(american["commence_time"], int)
        sides = american["bookmakers"][0]["markets"][0]["outcomes"]
        assert [item["price"] for item in sides] == [-125, 110]
        assert request(port, root + "/odds?bookmakers=missing", auth) == []
        assert request(port, root + "/events?commenceTimeFrom=2099-01-01T12:01:00Z", auth) == []
        assert request(port, "/v4/sports/upcoming/odds", auth) == [both]
        file.write_bytes(_quotes(price="1.89"))
        assert request(port, root + "/odds", auth) != [both]
        file.write_bytes(b"bad snapshot")
        request(port, root + "/odds", auth, status=503)


def test_v4_requires_explicit_supported_filters_and_private_header(auth, tmp_path):
    file = tmp_path / "source.csv"
    file.write_bytes(_quotes())
    with local(comparator=None, file=file, format="quotes_csv") as port:
        root = "/v4/sports/basketball_nba"
        for qs in ("apiKey=redacted", "markets=h2h,,totals", "oddsFormat=us", "bookmakers=A,A",
                   "markets=h2h&markets=spreads", "eventIds=", "markets=futures", "regions=us",
                   "commenceTimeTo=2001-09-01", "dateFormat=%0A", "date=2020-01-01T00:00:00Z",
                   "commenceTimeFrom=2026-01-02T00:00Z&commenceTimeTo=2026-01-01T12:00Z"):
            response = request(port, root + "/odds?" + qs, auth, status=400)
            assert "redacted" not in str(response)
        request(port, root + "/odds", None, status=401)
        request(port, root + "/odds", auth, headers={"X-API-Key": auth[7:]}, status=401)
        request(port, "/v1/events", None, headers={"X-API-Key": auth[7:]}, status=401)
        request(port, root + "/events/missing/odds", auth, status=404)
        request(port, root + "/events/a/odds?eventIds=a", auth, status=400)
        request(port, root + "/events?markets=spreads", auth, status=400)
        request(port, "/v4/historical/sports/basketball_nba/odds", auth, status=400)
        request(port, "/v4/historical/sports/basketball_nba/odds?date=2999-01-01T00:00Z", auth, status=400)
        request(port, "/v4/historical/sports/basketball_nba/odds?date=2020-01-01T00:00Z", auth, status=404)


def test_v4_archive_capture_cli_and_point_in_time_reads(auth, tmp_path, capsys, monkeypatch):
    from urllib.parse import urlencode

    folder, source = tmp_path / "history", tmp_path / "prices.csv"

    def save(data):
        source.write_bytes(data)
        with monkeypatch.context() as m:
            m.delenv("ABA_ODDS_TOKEN")
            api.main(["--archive", str(folder), "--file", str(source), "--format", "quotes_csv", "--capture"])
        receipt = json.loads(capsys.readouterr().out)
        assert set(receipt) == {"timestamp", "digest", "events"}
        return receipt["timestamp"]

    t1, t2 = save(_quotes()), save(_quotes(price="1.99"))
    source.write_bytes(_quotes(price="4.50"))  # Never fill an earlier snapshot from here.
    root = "/v4/historical/sports/basketball_nba/"
    with local(comparator=None, file=source, format="quotes_csv", archive=folder) as port:
        def data_at(stamp, path="odds", **args):
            return request(port, root + path + "?" + urlencode({"date": stamp, **args}), auth)
        a, b = data_at(t1), data_at(t2)
        assert a["previous_timestamp"] is None and a["next_timestamp"] == t2
        assert b["previous_timestamp"] == a["timestamp"] == t1 and b["next_timestamp"] is None
        assert a["research_only"] and not a["actionable"]
        for results, expected in [(a, 1.8), (b, 1.99)]:
            event, = results["data"]
            assert event["bookmakers"][0]["markets"][0]["outcomes"][0]["price"] == expected
            assert data_at(results["timestamp"], "events/a/odds")["data"] == event
        assert "bookmakers" not in data_at(t1, "events")["data"][0]
        assert isinstance(data_at(t1, dateFormat="unix")["timestamp"], (int, float))
        request(port, root + "odds?date=1970-01-01T00:00Z", auth, status=404)
        assert len(list(folder.glob("*.json"))) == 2
    # A replacement archive capture where every market expired must stay empty.
    t3 = save(_quotes(stamp="2000-01-01T12:00Z"))
    with local(comparator=None, archive=folder) as port:
        request(port, "/v4/sports/basketball_nba/odds", auth, status=404)
        assert data_at(t3)["data"] == []
        assert data_at(t2)["data"] == b["data"]
        last = sorted(folder.glob("*.json"))[-1]
        last.write_bytes(b"corrupt")
        request(port, root + "odds?" + urlencode({"date": t3}), auth, status=503)


def test_archive_cli_cannot_display_file_contents_or_paths(tmp_path, capsys):
    file = tmp_path / "private-input-name.csv"
    file.write_bytes(b"private-contents")
    for options in ([], ["--archive", str(tmp_path / "history"), "--file", str(file), "--format", "quotes_csv"]):
        with pytest.raises(SystemExit):
            api.main(["--capture", *options])
        assert "private-" not in capsys.readouterr().err
