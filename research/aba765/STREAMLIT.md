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
