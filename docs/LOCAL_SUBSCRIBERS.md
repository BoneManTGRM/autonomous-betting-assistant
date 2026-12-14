# Local subscriber reports

This workflow is for a single operator. It supports English and Spanish. You can review a market and prepare a report without a paid feed. No step places a wager, contacts subscribers, charges a card or trains the model.

## First session

1. Open **Compare odds** on the home page. Choose a workspace ID such as `season_1`. Use the same ID through the report and ledger.
2. Add a price using the form, paste a CSV, upload a CSV, or choose a compatible scan in this session. The form accepts UTC or Mexico City time. Enter the actual observation time and scheduled event start. Confirm only observations and analysis you have checked. Use the same event ID, selection and line when comparing different books.
3. Run the comparison. Check any exclusions and the earliest quote expiry. Open **Subscriber Intelligence** from the results.
4. Create a profile with a stable ID, positive bankroll, accessible books and limits. For multiple books use a list such as `caliente, playdoit`. Blank sports and markets allow all supported options. Zero limits mean review only. To reuse just the profiles, save the private profiles CSV. Profile imports update existing IDs only when you explicitly select that option.
5. Load existing records with **Manage recorded activity** or restore a private backup before building a new preview. If you have no history, you can start without it.
6. Review individual decisions. Select **Create individual reports**, build the package and verify the recipient. Download the printable HTML, TXT or CSV. Open the offline HTML in a browser to print or save a PDF. You can hide ledger history without disabling the limits.
7. Open **Subscriber Ledger** to record an actual receipt or enter a result. Choose one person for individual totals, or all subscribers for the operator view. Rebuild the preview after recording activity.

## Recording activity and applying limits

- From a current qualifying preview, select the subscriber and event. Enter the actual sportsbook, decimal price and amount, then select **Save pending receipt**. Return to the pending entry to save the observed result and any known fees. Viewing or downloading a preview never creates a receipt.
- For existing records or expired prices, use **Import CSV**. Use a blank template or a recipient worksheet. Remove unused rows. Keep the same subscriber and event IDs as in the preview. Each receipt needs its own ledger ID within the subscriber. Use decimal points and no thousands separators, for example `1234.50`. Preserve the `aba_csv_escaping` column if present. It lets ABA recover spreadsheet-safe text exactly.
- Supply `date` as the event date in Mexico City (`YYYY-MM-DD`) or as an ISO timestamp with a time zone. The event start takes precedence when both are present. Open receipts use `pending`. Use one unit throughout a profile and its history.
- Building the first valid ledger activates its complete contents for this workspace. A later CSV is a replacement preview. Review its rows before applying the replacement. A partial file will drop omitted entries if you choose to replace. An invalid import or a display filter never replaces the active ledger.
- The daily limit applies to each Mexico City event date and also caps the whole preview. Each recorded entry counts, including pushes. Cancellations release a slot. ABA excludes previously recorded events by ID. Pending stakes across all dates reduce the available bankroll. Update the profile bankroll to reflect settled gains or losses. If a date, event ID, result or pending amount is ambiguous, the affected profile gets zero proposed stake until corrected.
- Only recorded activity in the active workspace counts. Without a loaded ledger the cap applies to the preview alone. Activity in other accounts, workspaces or sessions cannot be detected automatically. The preview and exports check the same ledger version. Rebuild after edits.

## Saving and restoring a workspace

In **Subscriber Intelligence → Backup and restore**, download the private JSON before refreshing, logging out or closing the app. It contains all enabled and disabled profiles and the active subscriber ledger for that workspace. It omits credentials, preview decisions and the separate proof ledger. Keep it private. **The file is unencrypted.** The checksum can detect file damage but cannot prove who made the file.

To resume, use the same workspace ID and select your own backup (up to 10 MB). Check the profile and ledger counts. Restoring replaces both lists for that workspace, even when one list is empty. An invalid backup leaves both lists unchanged. Run the optimizer again with current prices. The proof ledger has separate local storage.

## Access

The default local session can be cleared by a refresh or restart. The default local app has no login. If `ABA_REQUIRE_LOGIN` is enabled, only the admin role can enter the three subscriber pages. This role check and workspace IDs do not provide hosted tenant isolation. See [owner deployment](OWNER_DEPLOYMENT.md) before considering network access.

## Eligibility and limitations

- A scan derived from market prices alone stays available for research with zero stake. A supported independent sports probability and an eligible quote are both required for a positive subscriber decision. Imported flags and checksums cannot establish that a provider or sports model is truthful.
- Each manual CSV row needs event identity, sport, selection, sportsbook, exact market, decimal price, future `event_start_utc`, and `price_timestamp` with a time zone. Use a fraction such as `0.62` or an explicit percentage such as `62%` for `model_probability`. Supply `sports_analysis_supported=true` only with independent analysis. The template has separate fields for model source, manual verification and attestation.
- Supported pre-event markets include moneyline, spread, run line, totals, team totals and player props. Supply the exact line where relevant, plus `team` for team totals or `player` and `prop_name` for player props. Live events, unverified entries, superseded quotes and arithmetic parlay estimates cannot become subscriber picks.
- Eligibility expires at event start or 15 minutes after observation, whichever is earlier. Reports recheck eligibility on download. Previously saved files remain snapshots. Recheck any price before reuse.
- The optimizer ranks qualifying offers only among accessible books. Conservative profiles require low risk, balanced profiles permit low and medium, and aggressive profiles also permit high. These are software rules, not calibrated probabilities of profit. The profit goal is descriptive.
- Each preview keeps at most one qualifying selection per event per person. The service rejects previews above 50,000 subscriber–market combinations. Split larger inputs into groups of subscribers to keep all competing offers together.
- Win rate uses wins and losses only. Ledger totals distinguish picks from unique events. Settled stake includes pushes and cancellations. Missing amounts stay unknown. A proposed stake is never a settlement receipt.

## Proof records

Record locks before the event using Odds Lock Pro. A prior prediction, a result, or a ready flag cannot establish a pre-event lock. Historical rows without original proof remain research records. Preserve any legacy file that fails the save checks, review the conflicting workspace or proof IDs, and work in a separate workspace while reconciling it. Local hashes check consistency only.

The project still needs a separate hosted service design for billing, subscriber authentication, API quotas and persistent tenant accounts. Those remain outside this local workflow.
