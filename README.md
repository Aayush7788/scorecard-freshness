# scorecard-freshness

A small check for the BEAR inherited-risk study ([ossf/wg-bear](https://github.com/ossf/wg-bear)):
how old are the Scorecard API results we would use for each dependency, and are we
asking the API for the right repo in the first place?

## What I found (snapshot 2026-12-10)

Sample: top 50 PyPI packages by downloads and 50 popular npm packages, the full
resolved graph from deps.dev, 812 dependency versions, 483 GitHub repos.

**1. The Scorecard API is case-sensitive, and lower-casing repo names loses data.**

| lookup | repos with a result |
|---|---|
| lower case (`chalker/safer-buffer`) | 376 / 483 (78%) |
| GitHub's own name | 395 / 483 (82%) |
| deps.dev's Scorecard spelling (`/v3/projects/...` → `scorecard.repository.name`) | 412 / 483 (85%) |
| freshest across all spellings | 414 / 483 (86%) |

- 38 repos come back 404 on lower case but have a result under another spelling,
  e.g. `ChALkeR/safer-buffer`, `microsoft/TypeScript`, `python-pillow/Pillow`, most of `es-shims/*`.
  That is about a third of the "missing Scorecard data" in this sample.
- 9 repos return a result from **2022-08-15** on the lower-case name and a current one on
  another spelling. No 404, just old data. `microsoft/tslib` is 5.5 (2022) vs 8.1 (now).
- For `Qix-/color`, `color-convert` and `color-string` the old result is above 4 and the
  current one below, so the spelling decides whether they count as weak at the `overall < 4` cut-off.

The 404 side of this was first reported by Partha-Shankar in
[ossf/wg-bear#40](https://github.com/ossf/wg-bear/pull/40), and the pilot there now retries
with deps.dev's spelling on a 404. The 2022 case is not covered by that retry, because the
lower-case lookup returns 200. Checked live on 2026-12-10:

| lower-case lookup | deps.dev spelling |
|---|---|
| `fb55/domelementtype` 2022-08-15, 6.7 | `FB55/domelementtype` 2026-12-07, 4.8 |
| `fb55/domhandler` 2022-08-15, 6.8 | `FB55/domhandler` 2026-12-07, 6.6 |
| `fb55/domutils` 2022-08-15, 6.8 | `FB55/domutils` 2026-12-07, 6.2 |
| `microsoft/tslib` 2022-08-15, 5.5 | `Microsoft/tslib` 2026-11-30, 8.1 |
| `qix-/color` 2022-08-15, 4.1 | `Qix-/color` 2026-11-30, 3.1 |
| `qix-/color-convert` 2022-08-15, 4.4 | `Qix-/color-convert` 2026-11-30, 3.3 |
| `qix-/color-string` 2022-08-15, 4.1 | `Qix-/color-string` 2026-11-30, 3.4 |
| `reactivex/rxjs` 2022-08-15, 6.5 | `ReactiveX/RxJS` 2026-11-30, 7.8 |
| `rich-harris/magic-string` 2022-08-15, 5.2 | `Rich-Harris/magic-string` 2026-11-30, 5.6 |

**2. Once the spelling is right, the results are mostly fresh.**

| | npm | PyPI |
|---|---|---|
| median scan age | 10 days | 10 days |
| older than 90 days | 10 / 379 (3%) | 0 / 35 |
| repo unchanged since the scanned commit | 311 / 378 (82%) | 19 / 35 (54%) |
| dependency version published after its repo was scanned | 76 / 594 (13%) | 1 / 36 (3%) |

So staleness on its own is small. The bigger risk is the lookup in point 1.

Full output: [`data/report.txt`](data/report.txt).

## Suggestion for the study

Look up Scorecard with the spelling from deps.dev's project endpoint, fall back to the
spelling in the package's source link and GitHub's `full_name`, and keep the newest
result. Record the spelling and scan date next to each score, and treat a 404 as
missing only when every spelling returned 404 (a timeout is not a 404).

## Limits

- 100 roots, a convenience sample. npm has far more repos (441) than PyPI (42), so the
  PyPI numbers are thin.
- Release graphs from deps.dev, not lockfiles.
- "Commits since scan" uses GitHub compare against the default branch.

## Run it

```
export GITHUB_TOKEN=...          # GitHub API: repo state and compare
uv run python src/collect.py     # writes data/collected.json, caches answers in data/raw
uv run python src/analyze.py     # prints the report
uv run pytest
```

Only final answers (200, 404) are cached. Network errors, 429 and 5xx are retried, then
reported as failed, and asked again on the next run.

License: Apache-2.0
