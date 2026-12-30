# Prediction Reports — frozen research supplement

The original 75 picks in assets/prediction_reports/frozen_20261229.json remain the scoring record. The separate supplement contains later observations and an experimental retrospective estimate for the same side. Never feed these values to the wager, lock, or verified-ticket pipeline.

## Sources and timing

- ESPN public scoreboard and injury listings, basketball/nba and hockey/nhl. Exact URLs are returned by report_evidence.endpoints per game. Odds are a paired scoreboard snapshot, never a confirmed sportsbook offer. The capture clock belongs to the observer.
- ESPN events must uniquely match home and away codes, scheduled UTC start and pregame status. NBA also requires ESPN event ID. NHL league IDs differ from ESPN IDs. The independent Gamecenter check remains available.
- Roster entries must match the scoreboard team ID and name. Dates on page two are individual status dates in Mexico City. They can precede the original capture. They do not establish starters or a player's status at that earlier time.
- Manual refresh uses two public GETs for the selected game. It only updates Streamlit session state and a separate PDF. Failures, mismatched IDs, ambiguous markets and post-start checks cannot substitute for original evidence.
- The five MLB reports remain historical audits. They are excluded from the model study.

## Reproduction

Run python -m tools.build_report_evidence CACHE_DIR from the repository root with an empty private directory for an initial pregame capture. Existing responses in the directory are reused. Do not regenerate an original capture after kickoff. A later fetch can differ. Use the committed supplement for the published issue. Run python -m tools.build_frozen_prediction_magazines to rebuild the two editions offline.

Historical final scores come from NHL weekly schedules and ESPN NBA regular-season team schedules, deduplicated by ID. From October 2025 through April 20, 2026, fit a separate logistic regression per league to home wins using a constant and the home minus away form index. Unit L2 penalty on the slope. Each team needs at least ten earlier games and three games in the relevant venue split. Weight season 50%, venue 30%, last ten 20%. NHL overtime or shootout losses earn half a form point. Exclude neutral games from evaluation. Reset histories between seasons. Evaluate without refitting from October through December 28, 2026. Baseline is the training home win fraction. Brier is mean squared probability error. Winner accuracy uses a 50% threshold. The historical results do not measure prospective watchlist accuracy or returns. Schedule corrections, feed coverage, and distribution changes remain possible.

The later estimate uses the original form values and the frozen side even when its estimated probability is below 50%. It excludes injuries. With decimal odds d, displayed edge is p - 1/d, hypothetical EV is p*d - 1, and stressed EV is p*(1 + 0.8*(d-1)) - 1. These use only original, unverified prices. No fees or verified delay. A later price does not fill a missing original. No multiplied odds or joint forecasts are assumed.
