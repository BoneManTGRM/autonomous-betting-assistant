# Session-only pre-ranking evidence

Pro Predictor and Volume retain a separate download of all **built** rows before
scanner scoring, adaptive ranking and decision filters. No evidence columns are
added to persisted rows. Viewing or downloading the snapshot does not call providers, train, write files, alter
history or launch a scan.

The stage is after provider truncation, summarization, optional existing market
calibration and build-time sport/date/team/book filters. It is not the whole
scanned population or a predeclared cohort. Stage probabilities are named as
stage values, not independent original raw-model or baseline forecasts.

The local stage capture clock is not prediction creation time, provider update
time, odds observation time or authenticated pre-event commitment. Original timing,
immutable model/baseline artifacts and canonical settlement identities remain
unknown. Training, promotion, packet readiness and predictive-gain proof remain
false. A hash detects internal changes only, not independent authenticity.

The immutable JSON retains order and duplicate rows. It includes only allowlisted
event/selection labels, supplied event time/market/line, stage probabilities and
prices/book display title/count. Unknown field names and values, API context,
outcomes, credentials and error payloads are not exported. Allowed text may still
contain sensitive text supplied upstream: this is not a secret scanner. Review
downloads before sharing. Nonfinite numbers are explicitly invalid numeric tags.

Limits: 1–1000 rows, 10,000 characters per retained text field, 8,000,000 UTF-8
bytes including the digest. Unsupported values or any limit failure reject the
entire snapshot, never silently truncating it. Failure affects evidence only,
not existing predictions. Each requested run clears previous session
predictions and stage evidence before checking the API key. A run with no built rows has no snapshot.
If no decisions pass, the original pre-ranking data is still available immediately
on the predictor and in Forward Test Tracker. Downloads keep the original
route and stage capture time across reruns or route changes. Session loss
removes the snapshot. It is never saved to the server by this panel. The existing passed-row
download and its schema are unchanged.

## Reviewing a scan

Open Forward Test Tracker and select **Prepare future predictions**. The current
workspace's snapshot lists every captured row, the count of distinct nonblank
text event IDs and the number of rows without a text ID. Review checks the
saved row metadata, schema, canonical JSON and SHA256 before displaying or
offering the download. The reviewed rows never fill in preparation fields
automatically. The preparation and verification rules remain unchanged.

## Research and lock behavior

The two predictors rank market-derived probabilities. Each selection now keeps
its own reporting book count, best bookmaker, best price and separate average.
The displayed prices lack independently verified observation times. Neither
contextual summaries nor saved pattern adjustments supply an independent sports
forecast for these rows. They stay on a research watchlist with zero proposed
stake and cannot be automatically locked or promoted to official picks. An
operator can still inspect future rows in Odds Lock Pro and make a zero-stake
research record. The subscriber workflow checks separately supplied sports
forecasts and quote evidence.
