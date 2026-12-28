# ABA Signal Pro 7.65 · Optional MLB research

Open lab.html locally in a browser for the combined-price and full-rollover calculators. No server, account or API needed. A private summary.json adds paired comparisons. The page reads it locally. No uploads or wagers.

This directory is independent of the production application, odds importer and ledger. On the research branch, the optional [Streamlit Ticket Lab](STREAMLIT.md) can run the replay and study checks in isolated processes. Keep research outputs outside the repository. The summary is marked research_only and actionable=false. Results remain HOLD. No unseen results or performance guarantee are implied.

## Reproduce a private replay

Use Python 3.12 and g++ with C++17. From this directory, after activating a separate virtual environment, run

    python -m pip install -r requirements-research.txt
    python -m pytest -q checks.py
    python replay.py /private/ABA-7.64-Research.zip /private/new-run

Use an authorized copy of the historical 7.64 research archive. It contains precomputed features and historical candidate pools. The repository intentionally excludes all historical inputs. replay.py requires a new directory, reads only the 13 named data files, hashes them and runs the checked-in code. The archive's programs never run. A failed run can leave partial files. Only use a completed summary.json.

## Reading the outputs

* cards764.py, pitch.cpp and fair764.py produce 5,000 scoring scenarios per eligible game from cards and pitch profiles before joining the price grid. Count effects, relief changes, base advancement and extra innings are approximations.
* compete.py compares the existing 7.62 benchmark, baseball, market, hybrid, one-swap and strict policies. frozen.csv precedes the grade join. Independent leg products are proxies. Assume a five-minute delay, a maximum deterioration of 0.02 per leg, 20% lower winning profit and a 0.005 fee per stake. Missing prices are excluded.
* challenge.py evaluates bookmaker stress, triple selections, sequential paths and warnings. replication764.py is a post-hoc road-team control. A rollover waits for the preceding step to settle and has no single combined price. Historical settlement timing is assumed.
* review.py compares each challenger with 7.62 on common graded starts. It resamples whole slate dates 5,000 times using seed 765. The interval spans the central 95% of resampled ROI differences. worst_drop_one_date is the smallest return difference after removing one date. It does not correct for overlapping paths, model search or quote attrition. No model is automatically promoted.

## Separate prospective protocol

blind764.py prints a local code manifest. With a plan, externally pinned digest, submitted records and separate issuer registry it checks a complete schedule using cohort.py, signed.py and evidence.py. checks.py supplies synthetic examples only. The retained 764 protocol identifier describes the study format. Verify issuer identity, independence, timestamps, model lineage, schedule coverage and settlement externally. No study is registered by this package. intake.py contains an opt-in read-only receipt collector for separately provisioned signed quote sources. Neither the lab nor replay.py calls it. Never commit private records or credentials.
