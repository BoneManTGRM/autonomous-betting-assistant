# ABA Odds

Compare two books by hand or process an authorized snapshot. This feature makes no outbound requests, takes no sportsbook credentials and spends no provider credits. It cannot discover new prices on its own.

## Without a data subscription

1. In **Fresh Odds Slate Builder**, expand **ABA Odds · No paid API**.
2. Choose **Quotes CSV → Enter prices**. Enter the event and start in UTC, then enter decimal odds for every side. Leave the observation time blank if you do not know it. Choose **Compare a second book** for price shopping.
3. Select **Compare prices**. Save the comparison before changing inputs. The JSON contains every included book. The CSV contains the best price per side for private Market Optimizer research. Neither export is a prediction or a betting ticket.

In Spanish, open **Generador de cuotas recientes → ABA Odds · Sin API de pago → CSV de momios → Ingresar momios**. The separate The Odds API fetch on this page starts disabled. Enabling it only unlocks the fetch button. A fetch requires a configured key and may consume credits.

Only use data you may process in the relevant environment. Files selected in a hosted Streamlit session are sent to that server. Use the local version for private-only files. Keep snapshots and credentials out of version control. Do not resell third-party price feeds or distribute unlicensed files or exports.

## Optional local HTTP API

The Streamlit page calls the comparison function directly. It never opens an HTTP listener. For private integrations on your own machine with Python 3.11 or 3.12, install the repository requirements in a virtual environment. Use this example from the project directory in a Bash shell.

```bash
python -m pip install -r requirements.txt
export ABA_ODDS_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
python -m autonomous_betting_agent.odds_server --file "$HOME/aba-quotes.csv" --format quotes_csv &
server_pid=$!
```

Keep this terminal open. Once the service has started, run the following in the same terminal. The token stays out of the URL and command arguments.

```bash
python - <<'PY'
from http.client import HTTPConnection
import json, os
connection = HTTPConnection("127.0.0.1", 8717, timeout=15)
headers = {"Authorization": "Bearer " + os.environ["ABA_ODDS_TOKEN"]}
connection.request("GET", "/v1/odds?market=h2h", headers=headers)
response = connection.getresponse()
data = json.loads(response.read())
print(response.status, data.get("error", ""), len(data.get("events", [])))
connection.close()
PY
kill "$server_pid"
unset ABA_ODDS_TOKEN
```

The server accepts only local HTTP requests with the expected Host header and the local token. No browser Origin, compression, chunked uploads or public proxy. Never expose this single-user service to the internet. Use a regular file and replace it atomically. Each GET reads the configured snapshot again and applies the current clock. A missing or invalid configured file returns 503 with no cached fallback. Omit both file arguments to use POST alone.

| Method and path | Result |
| --- | --- |
| GET /health | Authentication and configuration status. Does not validate the snapshot. |
| GET /v1/sports | Distinct competitions in the accepted events |
| GET /v1/events | Accepted event metadata without prices |
| GET /v1/odds | Comparison, optionally filtered by exact sport_key, event_id and market. Filtered results omit global exclusions. |
| POST /v1/compare/{format} | Raw file body, up to 2,000,000 bytes. No writes. Malformed inputs return 422. |

See the [OpenAPI 3.1 contract](aba-odds.openapi.json). Each call stands alone. For Python without HTTP use `compare_odds(data, format)` from `autonomous_betting_agent.aba_odds`, where data contains bytes.

## Supported files

- **quotes_csv** accepts UTF-8. The example is fictional and intentionally undated. Use one event ID per fixture, decimal odds and ISO 8601 timestamps with offsets. An optional final status column accepts open, suspended or closed.
- **odds_json** accepts an array using the [documented v4 decimal format](https://the-odds-api.com/liveapi/guides/v4/). Include sport_title, bookmaker key and title, a complete market, and last_update when known. Only h2h, spreads and totals are supported. No key, URL or live request is needed. Check [provider use restrictions](https://the-odds-api.com/terms-and-conditions.html) before processing a snapshot.
- **football_data** accepts compatible UK-time soccer CSVs with Div, Date, Time, HomeTeam and AwayTeam. It reads supported individual book columns, skips closing prices and aggregates, and treats scored matches as historical. No bookmaker observation time is inferred. Respect [Football-Data's private-use conditions](https://football-data.co.uk/data.php). No data is bundled or fetched.

```csv
event_id,sport_key,sport_title,commence_time,home_team,away_team,bookmaker,market,selection,point,decimal_odds,last_update
demo,basketball,Example League,2099-01-01T17:00Z,North,South,Example A,h2h,North,,1.80,
demo,basketball,Example League,2099-01-01T17:00Z,North,South,Example A,h2h,South,,2.05,
```

Use exact team names for h2h and spreads, plus Draw for soccer h2h. For totals use Over and Under at the same point. For spreads enter opposite points. Use only comparable rules, periods and fixed-odds books. Exchange commission, split handicaps, different overtime rules and individual betting limits are outside the model. Known exchange labels are excluded. Names alone cannot establish a source's identity.

## Reading the comparison

For each book, ABA sums reciprocal prices and divides each reciprocal by that sum. It averages those normalized probabilities across complete books for the same line. Outcomes align with the prices array in each book. The best quote is shown separately, with its raw implied probability. For whole-number lines the comparison is conditional on no push. Market percentages are descriptive. A user-supplied time cannot verify a price or establish a predictive edge.

A newer observation replaces the entire market at that book. An incomplete, withdrawn or conflicting update cannot restore older prices. A market timestamp takes precedence over a book timestamp. Recent means observed before kickoff, at most the comparison time and under 15 minutes old. Expiry is ABA's cutoff at the earlier of kickoff and 15 minutes after observation. The actual quote can change sooner. Undated prices never join dated ones on the same line. Exclusion counts cover different levels such as books and events and should not be added as a count of games.

## Private v4 queries and history

ABA supports a subset of [The Odds API's public v4 routes](https://the-odds-api.com/liveapi/guides/v4/). This local service reads your own authorized files. Its IDs, coverage and response extensions are specific to ABA. The [v4 OpenAPI contract](aba-odds-v4.openapi.json) describes the supported operations. Existing v1 clients can keep using the original endpoints.

### Save a snapshot

Use the same private archive directory each time you want to save a new complete comparison. Run the following from the installed project or extracted kit. It exits after one capture. No server or token is needed for this local command.

```bash
python -m autonomous_betting_agent.odds_server --capture \
    --archive "$HOME/.aba-odds-history" \
    --file "$HOME/aba-quotes.csv" --format quotes_csv
```

Save the printed UTC timestamp and digest. The command sets capture time from the computer clock. It never assigns that time to an undated price. The directory must be private and outside the project and any Git checkout. ABA creates it if needed. On POSIX its permissions must be 0700. Restrict access to your own account on Windows. Each new capture replaces the full set seen by subsequent historical queries. Capture one complete slate per archive, including any withdrawals. A valid empty comparison supersedes earlier offers.

The files contain normalized prices, so keep them private. The index and SHA-256 chain help detect damage. They cannot prove when a book offered a price or prevent replacement of the whole archive. Back up the entire directory while no process is writing. Restore it together from a trusted backup if a partial write or damaged file prevents access. Do not remove individual snapshots to make an older price reappear.

### Read prices

Use the local token setup above, then start the server with both sources. The current file and the archive are independent. The HTTP service cannot write to the archive.

```bash
python -m autonomous_betting_agent.odds_server --archive "$HOME/.aba-odds-history" \
    --file "$HOME/aba-quotes.csv" --format quotes_csv
```

All routes require the local bearer token. On v4 only, a client may instead supply the same local token in the `x-api-key` header. Do not use both headers, a key in the URL, or a provider key. Use only **http://127.0.0.1:8717**. Do not publish or proxy this service.

| GET path | What it returns |
| --- | --- |
| `/v4/sports` | Sport keys and titles found in the accepted pregame data |
| `/v4/sports/{sport}/events` | Fixture details without prices |
| `/v4/sports/{sport}/odds` | Events with prices grouped by book, market and outcome |
| `/v4/sports/{sport}/events/{id}/odds` | One event with matching prices, or 404 |
| `/v4/historical/sports/{sport}/events` | Events in the last capture at or before the required date |
| `/v4/historical/sports/{sport}/odds` | Prices from that capture |
| `/v4/historical/sports/{sport}/events/{id}/odds` | One event from that capture |

For example, use the GET client above with these paths. Replace the sport, IDs, ABA book keys and date with values from your own data. The example date is illustrative.

```text
/v4/sports/basketball/events?eventIds=demo
/v4/sports/basketball/odds?markets=h2h,spreads,totals&bookmakers=examplea
/v4/sports/upcoming/odds?oddsFormat=american
/v4/historical/sports/basketball/odds?date=2026-01-10T18:00:00Z
```

- The default market is h2h. Specify markets and bookmakers as comma-separated lists. Use the exact normalized keys returned by ABA. Current upcoming odds cover up to eight matching pregame events across sports. Completed, live and unsupported markets are excluded.
- The sport-specific event and odds lists support eventIds, commenceTimeFrom and commenceTimeTo. Times are inclusive ISO 8601 with offsets. Use Z for UTC or URL-encode the plus sign in an offset.
- Decimal odds retain the supplied price. American odds round to whole numbers for display. Event and book times default to ISO. Use dateFormat=unix for seconds. Absence of last_update means unknown. A shared book timestamp appears only when the included markets share one observation time.
- Historical reads require an ISO date no later than now. The wrapper contains timestamp, previous_timestamp, next_timestamp and data. A neighboring time is navigation metadata. It does not supply prices for the requested snapshot. There is no history before the first capture. The wrapper describes what ABA saved at that instant, even if a requested date falls much later. Old snapshots never establish present availability.
- Unsupported filters, including regions, return 400. A missing source or no prior snapshot returns 404. An unreadable or damaged source returns 503. No fallback calls a provider. Uploaded ABA research exports are blocked from the provider intake paths when their origin markers are present.
