# Local subscriber reports

This workflow is for a single operator. It supports English and Spanish. You can review a market and prepare a report without a paid feed. No step places a wager, contacts subscribers, charges a card or trains the model.

## First session

1. Open **Compare odds** on the home page. Choose a workspace ID such as `season_1`. Use the same ID through the report and ledger.
2. Add a price using the form, paste a CSV, upload a CSV, or choose a compatible scan in this session. The form accepts UTC or Mexico City time. Enter the actual observation time and scheduled event start. Confirm only observations and analysis you have checked. Use the same event ID, selection and line when comparing different books.
3. Run the comparison. Check any exclusions and the earliest quote expiry. Open **Subscriber Intelligence** from the results.
4. Create a profile with a stable ID, positive bankroll, accessible books and limits. For multiple books use a list such as `caliente, playdoit`. Blank sports and markets allow all supported options. Zero limits mean review only. To reuse profiles, save the private profiles CSV and import it after reopening the app. Imports update existing IDs only when you explicitly select that option.
5. Build the preview and review individual decisions. Select **Create individual reports**, build the package, verify the recipient and download their TXT or CSV. A ledger is optional. Keep all administrator and profile downloads private.
6. Open **Subscriber Ledger** to capture outcomes. Download a blank template or a recipient worksheet. Record actual terms and results, remove unused rows and import the file. Choose one person for individual totals, or all subscribers for the operator view. Save a private CSV for the next session.

A browser refresh or server restart can clear profiles, previews and imported worksheets. The proof ledger has separate local storage. Protect your backups. The default local app has no login. If `ABA_REQUIRE_LOGIN` is enabled, only the admin role can enter the three subscriber pages. This role check and workspace IDs do not provide hosted tenant isolation. See [owner deployment](OWNER_DEPLOYMENT.md) before considering network access.

## Eligibility and limitations

- A scan derived from market prices alone stays available for research with zero stake. A supported independent sports probability and an eligible quote are both required for a positive subscriber decision. Imported flags and checksums cannot establish that a provider or sports model is truthful.
- Each manual CSV row needs event identity, sport, selection, sportsbook, exact market, decimal price, future `event_start_utc`, and `price_timestamp` with a time zone. Use a fraction such as `0.62` or an explicit percentage such as `62%` for `model_probability`. Supply `sports_analysis_supported=true` only with independent analysis. The template has separate fields for model source, manual verification and attestation.
- Supported pre-event markets include moneyline, spread, run line, totals, team totals and player props. Supply the exact line where relevant, plus `team` for team totals or `player` and `prop_name` for player props. Live events, unverified entries, superseded quotes and arithmetic parlay estimates cannot become subscriber picks.
- Eligibility expires at event start or 15 minutes after observation, whichever is earlier. Reports recheck eligibility on download. Previously saved files remain snapshots. Recheck any price before reuse.
- The optimizer ranks qualifying offers only among accessible books. Conservative profiles require low risk, balanced profiles permit low and medium, and aggressive profiles also permit high. These are software rules, not calibrated probabilities of profit. The profit goal is descriptive.
- Each preview keeps at most one qualifying selection per event per person. The daily count is a cap on that preview. It cannot track activity across separate previews, days or accounts. The service rejects previews above 50,000 subscriber–market combinations. Split larger inputs into groups of subscribers to keep all competing offers together.
- Win rate uses wins and losses only. Ledger totals distinguish picks from unique events. Settled stake includes pushes and cancellations. Missing amounts stay unknown. A proposed stake is never a settlement receipt.

## Proof records

Record locks before the event using Odds Lock Pro. A prior prediction, a result, or a ready flag cannot establish a pre-event lock. Historical rows without original proof remain research records. Preserve any legacy file that fails the save checks, review the conflicting workspace or proof IDs, and work in a separate workspace while reconciling it. Local hashes check consistency only.

The project still needs a separate hosted service design for billing, subscriber authentication, API quotas and persistent tenant accounts. Those remain outside this local workflow.
