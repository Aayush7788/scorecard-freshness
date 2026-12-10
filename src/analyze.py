# SPDX-License-Identifier: Apache-2.0
"""How old are the Scorecard results an inherited-risk study would use?

Reads data/collected.json and prints, per ecosystem:
  - how old each repo's latest Scorecard result is on the collection date
  - how many commits the repo got after the scanned commit
  - how often the dependency version in use was published after the scan,
    so the score describes older code than the one shipped
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path


def parse_time(s: str) -> datetime:
    # The Scorecard API returns both "2026-11-30" and "2026-12-06T07:09:53Z".
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def pct(part: int, whole: int) -> str:
    return f"{part}/{whole} ({100 * part / whole:.0f}%)" if whole else "0/0"


def quantile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def repo_rows(data: dict) -> list[dict]:
    """One row per (ecosystem, repo) that a dependency in that ecosystem maps to."""
    collected = parse_time(data["collected_at"])
    seen: dict[tuple[str, str], dict] = {}
    for key, info in data["versions"].items():
        repo = (info.get("repo") or "").lower()
        if not repo:
            continue
        system = key.split(":", 1)[0]
        if (system, repo) in seen:
            continue
        r = data["repos"][repo]
        card, gh = r["scorecard"], r["github"]
        row = {"system": system, "repo": repo, "scored": card["status"] == 200}
        if row["scored"]:
            row["age_days"] = (collected - parse_time(card["date"])).days
            row["score"] = card["score"]
            row["commits_since"] = gh.get("commits_since_scan") if gh.get("status") == 200 else None
            row["archived"] = gh.get("archived", False)
        seen[(system, repo)] = row
    return list(seen.values())


def version_rows(data: dict) -> list[dict]:
    """One row per dependency version whose repo has a Scorecard result."""
    rows = []
    for key, info in data["versions"].items():
        repo = (info.get("repo") or "").lower()
        if not repo or info.get("status") != 200 or not info.get("published_at"):
            continue
        card = data["repos"][repo]["scorecard"]
        if card["status"] != 200:
            continue
        rows.append({
            "system": key.split(":", 1)[0],
            "key": key,
            "published_after_scan": parse_time(info["published_at"]) > parse_time(card["date"]),
        })
    return rows


def casing_rows(data: dict) -> list[dict]:
    """Compare a lower-case lookup (what most pilots do) with the freshest spelling."""
    collected = parse_time(data["collected_at"])
    rows = []
    for repo, r in data["repos"].items():
        by_spelling = r.get("scorecard_by_spelling", {})
        naive = by_spelling.get(repo, {"status": None})
        best = r["scorecard"]
        if naive["status"] is None:
            continue
        row = {"repo": repo, "naive_status": naive["status"], "best_status": best["status"]}
        if naive["status"] == 200 and best["status"] == 200:
            row["naive_age"] = (collected - parse_time(naive["date"])).days
            row["best_age"] = (collected - parse_time(best["date"])).days
            row["naive_score"], row["best_score"] = naive["score"], best["score"]
        rows.append(row)
    return rows


def casing_summary(data: dict) -> dict:
    rows = casing_rows(data)
    false_missing = [r for r in rows if r["naive_status"] == 404 and r["best_status"] == 200]
    both = [r for r in rows if "naive_age" in r]
    stale = [r for r in both if r["naive_age"] - r["best_age"] > 30]
    flips = [r for r in stale if (r["naive_score"] < 4) != (r["best_score"] < 4)]
    return {
        "repos": len(rows),
        "naive_found": sum(r["naive_status"] == 200 for r in rows),
        "best_found": sum(r["best_status"] == 200 for r in rows),
        "false_missing": sorted(r["repo"] for r in false_missing),
        "stale": sorted((r["repo"], r["naive_age"], r["best_age"], r["naive_score"], r["best_score"]) for r in stale),
        "weak_label_flips": sorted(r["repo"] for r in flips),
    }


def summarize(data: dict) -> dict:
    repos = repo_rows(data)
    versions = version_rows(data)
    result = {}
    for system in sorted({r["system"] for r in repos}):
        rs = [r for r in repos if r["system"] == system]
        scored = [r for r in rs if r["scored"]]
        ages = [r["age_days"] for r in scored]
        moved = [r["commits_since"] for r in scored if r["commits_since"] is not None]
        weak = [r for r in scored if r["score"] is not None and r["score"] < 4]
        vs = [v for v in versions if v["system"] == system]
        result[system] = {
            "repos": len(rs),
            "scored": len(scored),
            "age_median": statistics.median(ages) if ages else None,
            "age_p90": quantile(ages, 0.9),
            "age_over_30": sum(a > 30 for a in ages),
            "age_over_90": sum(a > 90 for a in ages),
            "age_over_180": sum(a > 180 for a in ages),
            "with_commit_info": len(moved),
            "unchanged_since_scan": sum(m == 0 for m in moved),
            "commits_median": statistics.median(moved) if moved else None,
            "commits_over_50": sum(m > 50 for m in moved),
            "weak": len(weak),
            "weak_over_90": sum(r["age_days"] > 90 for r in weak),
            "archived": sum(r["archived"] for r in scored),
            "versions_scored": len(vs),
            "versions_published_after_scan": sum(v["published_after_scan"] for v in vs),
        }
    return result


def report(summary: dict, collected_at: str) -> str:
    lines = [f"collected {collected_at}", ""]
    for system, s in summary.items():
        n = s["scored"]
        lines += [
            f"## {system}",
            f"repos with a Scorecard result: {pct(n, s['repos'])}",
            f"scan age in days: median {s['age_median']}, p90 {s['age_p90']}",
            f"  older than 30 days:  {pct(s['age_over_30'], n)}",
            f"  older than 90 days:  {pct(s['age_over_90'], n)}",
            f"  older than 180 days: {pct(s['age_over_180'], n)}",
            f"commits on the default branch since the scanned commit (median {s['commits_median']}):",
            f"  none:     {pct(s['unchanged_since_scan'], s['with_commit_info'])}",
            f"  over 50:  {pct(s['commits_over_50'], s['with_commit_info'])}",
            f"weak repos (overall < 4) older than 90 days: {pct(s['weak_over_90'], s['weak'])}",
            f"archived repos with a result: {s['archived']}",
            f"dependency versions published after their repo was scanned: "
            f"{pct(s['versions_published_after_scan'], s['versions_scored'])}",
            "",
        ]
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", default="data/collected.json")
    p.add_argument("--json", help="also write the summary to this file")
    args = p.parse_args(argv)
    data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    summary = summarize(data)
    print(report(summary, data["collected_at"]))
    case = casing_summary(data)
    print("## repo name casing (lower-case lookup vs freshest spelling)")
    print(f"repos with a result: {case['naive_found']}/{case['repos']} lower-case, {case['best_found']}/{case['repos']} best spelling")
    print(f"404 on lower case but scored under another spelling: {len(case['false_missing'])}")
    for name in case["false_missing"]:
        print(f"  {name}")
    print(f"lower-case result more than 30 days older than the freshest: {len(case['stale'])}")
    for repo, na, ba, ns, bs in case["stale"]:
        print(f"  {repo}: {na} days old, score {ns}  vs  {ba} days, score {bs}")
    print(f"weak label (< 4) changes with the spelling: {case['weak_label_flips']}")
    summary["casing"] = case
    if args.json:
        Path(args.json).write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
