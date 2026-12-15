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

The server accepts only local HTTP requests with the expected Host header and bearer token. No browser Origin, compression, chunked uploads or public proxy. Never expose this single-user service to the internet. Use a regular file and replace it atomically. Each GET reads the configured snapshot again and applies the current clock. A missing or invalid configured file returns 503 with no cached fallback. Omit both file arguments to use POST alone.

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
