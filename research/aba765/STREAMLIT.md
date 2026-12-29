# Ticket Lab in ABA Signal Pro

Run the original streamlit_app.py entry point. Open Show advanced tools → Ticket Lab. In Spanish, open Mostrar herramientas avanzadas → Laboratorio de boletos. The page uses the shared theme, language selector and active workspace. No change to the Streamlit deployment, main entry point or default API settings is needed.

* Parlay reviews two to four current Pro Predictor or Fresh Odds Slate Builder selections through ABA's existing parlay analysis. The manual scenario is independent of the selected rows. It never treats a product of leg prices as a verified quote.
* Chain compounds hypothetical proceeds after settlement and stops on the first loss. Model inputs and results never enter the official ledger.
* Replay accepts an ABA 7.65 summary JSON under 1 MB. Uploaded summaries travel to the Streamlit server. Use the offline HTML for a local-only file. The matched comparison uses common graded starts and resamples by date.
* Evidence checks an operator-provisioned study. It never asks a visitor for credentials or contacts a book.

## Optional private operator setup

Leave both settings unset on shared installations. They enable read access to results for everyone who can open that Streamlit instance. Use a private, access-controlled instance with the research dependencies and g++ installed. Do not commit data, configuration or keys.

Set ABA_PRIVATE_REPLAY_ARCHIVE to an absolute path to the authorized 7.64 archive to enable a full replay. The button runs the bundled code locally on the server in a new temporary directory. It returns summary, comparison, market, pricing-pressure, failure, chain, triple, warning and replication results to that session. Clear session results when done.

Set ABA_PRIVATE_STUDY_DIR to an absolute directory containing plan.json, pin.txt, records.json and trust.json to check a signed forward cohort. See README.md for the independent trust requirements. A successful structural check does not certify profitability.

## Pro Predictor

Open Pro Predictor → ABA 7.65 · MLB tickets & chains. Both the regular page and the sidebar's Volume page use the same panel as Ticket Lab. The panel expands after a successful scan. Changing a research control reruns the panel without starting a scan. The original ranker, filters, handoff and proof ledger remain separate.

The automatic shortlist reads the active workspace's latest handoff. For each exact bookmaker name, it uses the first ranked pick for each of up to 16 distinct future baseball_mlb games with complete inputs. It excludes overlapping teams. Choose two, three or four games. The top 12 combinations are ordered by the Fréchet lower bound max(0, sum(p) − n + 1), then by the product of market probabilities. The bound assumes the individual probabilities are correct. It cannot account for errors in those probabilities. This is a new market-based screen. It has no measured win rate. The historical 7.62 replay used a different selection rule and historical price products.

The displayed price hurdle uses a 0.5% fee, 20% cut to winning profit and 10% modeled ROI objective. The manual example has its own inputs. A ticket export includes its exact games, markets, lines and book. No combined odds are manufactured from individual prices.

For a structural check, provide a JSON object containing lock, quotes, origins and receipts as defined in evidence.py. Copy the exported ticket_id, book and legs unchanged into the lock. The protocol requires half-point lines, two independent origins and matching combined prices at decision and exactly 300 seconds later. Moneyline tickets remain exploratory. The check uses the smallest of direct, offset and lower forecasts. User uploads cannot establish provenance. See tests/test_predictor_ticket_evidence.py for synthetic examples.

The Evidence tab also accepts an ordered JSON list of two to four settled chain steps with game, confirmed, won, initial, price, decision, filled, start and settled fields. All times must be UTC. Each fill occurs five minutes after decision, and the previous game must settle before the next decision. An upload is unverified and never contributes to the signed cohort.

Use an isolated preview with no production secrets, provider keys, shared storage or paid scans. Keep private inputs on a separate controlled instance.
