# SPDX-License-Identifier: Apache-2.0
"""Collect dependency graphs, Scorecard results and repo state for a sample of roots.

deps.dev gives the resolved graph and the source repo of every dependency.
The Scorecard API gives the latest result for each repo, with its scan date and
the commit it scanned. The GitHub API tells us how far the repo has moved since.

Responses are cached under data/raw so a rerun is cheap. Only answers that are
final (200 and 404) are cached. Network errors, 429 and 5xx are retried and then
reported as errors, never written to the cache.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

DEPSDEV = "https://api.deps.dev/v3"
SCORECARD = "https://api.securityscorecards.dev/projects/github.com"
GITHUB = "https://api.github.com"

GITHUB_REPO = re.compile(r"github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?(?:[/#?].*)?$", re.I)


class Http:
    def __init__(self, cache_dir: Path, github_token: str | None = None):
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.github_token = github_token

    def get(self, url: str) -> tuple[int, object | None]:
        """Return (status, json). status is 200, 404 or -1 for a failure we gave up on."""
        path = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            return saved["status"], saved["body"]

        headers = {"User-Agent": "scorecard-freshness-study"}
        if self.github_token and url.startswith(GITHUB):
            headers["Authorization"] = f"Bearer {self.github_token}"

        for attempt in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:
                    status, body = 200, json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    status, body = 404, None
                    break
                if e.code in (403, 429) or e.code >= 500:
                    time.sleep(2 ** attempt)
                    continue
                return e.code, None
            except (urllib.error.URLError, TimeoutError):
                time.sleep(2 ** attempt)
        else:
            return -1, None

        path.write_text(json.dumps({"url": url, "status": status, "body": body}), encoding="utf-8")
        return status, body


def q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


def github_repo(url: str | None) -> str | None:
    """'https://github.com/Psf/requests.git' -> 'Psf/requests'. Case is kept on purpose:
    the Scorecard API is case-sensitive."""
    if not url:
        return None
    m = GITHUB_REPO.search(url.strip())
    if not m:
        return None
    return f"{m.group(1)}/{m.group(2)}"


def default_version(http: Http, system: str, name: str) -> str | None:
    status, body = http.get(f"{DEPSDEV}/systems/{system}/packages/{q(name)}")
    if status != 200:
        return None
    for v in body.get("versions", []):
        if v.get("isDefault"):
            return v["versionKey"]["version"]
    return None


def dependency_graph(http: Http, system: str, name: str, version: str) -> list[dict] | None:
    url = f"{DEPSDEV}/systems/{system}/packages/{q(name)}/versions/{q(version)}:dependencies"
    status, body = http.get(url)
    if status != 200:
        return None
    return [
        {"name": n["versionKey"]["name"], "version": n["versionKey"]["version"], "relation": n["relation"]}
        for n in body.get("nodes", [])
    ]


def version_info(http: Http, system: str, name: str, version: str) -> dict:
    status, body = http.get(f"{DEPSDEV}/systems/{system}/packages/{q(name)}/versions/{q(version)}")
    if status != 200:
        return {"status": status}
    source = next((l["url"] for l in body.get("links", []) if l.get("label") == "SOURCE_REPO"), None)
    return {
        "status": 200,
        "published_at": body.get("publishedAt"),
        "deprecated": body.get("isDeprecated", False),
        "repo": github_repo(source),
    }


def scorecard(http: Http, repo: str) -> dict:
    status, body = http.get(f"{SCORECARD}/{repo}")
    if status != 200:
        return {"status": status}
    return {
        "status": 200,
        "date": body.get("date"),
        "commit": (body.get("repo") or {}).get("commit"),
        "score": body.get("score"),
    }


def depsdev_scorecard_name(http: Http, repo: str) -> str | None:
    """The spelling deps.dev used when it fetched this repo's Scorecard result."""
    status, body = http.get(f"{DEPSDEV}/projects/{q('github.com/' + repo)}")
    if status != 200:
        return None
    return github_repo(((body.get("scorecard") or {}).get("repository") or {}).get("name"))


def scorecard_by_casing(http: Http, repo: str, names: set[str], github_name: str | None) -> dict:
    """Look the repo up under every spelling we know of: the ones deps.dev links
    gave, lower case, GitHub's own name, and the one deps.dev's Scorecard copy uses.
    The API keeps separate (sometimes years old) results per spelling."""
    spellings = set(names) | {n.lower() for n in names}
    for extra in (github_name, depsdev_scorecard_name(http, repo)):
        if extra:
            spellings.add(extra)
    return {name: scorecard(http, name) for name in sorted(spellings)}


def freshest(results: dict) -> dict:
    """Pick the newest result across spellings. Missing only if every spelling said 404."""
    found = [c for c in results.values() if c["status"] == 200 and c.get("date")]
    if found:
        return max(found, key=lambda c: c["date"][:10])
    if results and all(c["status"] == 404 for c in results.values()):
        return {"status": 404}
    return {"status": -1}


def repo_state(http: Http, repo: str, scanned_commit: str | None) -> dict:
    status, body = http.get(f"{GITHUB}/repos/{repo}")
    if status != 200:
        return {"status": status}
    state = {
        "status": 200,
        "archived": body.get("archived", False),
        "pushed_at": body.get("pushed_at"),
        "default_branch": body.get("default_branch"),
        "full_name": body.get("full_name"),
        "commits_since_scan": None,
    }
    if scanned_commit and state["default_branch"]:
        cstatus, cbody = http.get(f"{GITHUB}/repos/{repo}/compare/{scanned_commit}...{q(state['default_branch'])}")
        if cstatus == 200:
            state["commits_since_scan"] = cbody.get("ahead_by")
    return state


def collect(roots: dict[str, list[str]], http: Http, workers: int = 8) -> dict:
    out = {"collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "roots": [], "versions": {}, "repos": {}}

    def one_root(item):
        system, name = item
        version = default_version(http, system, name)
        graph = dependency_graph(http, system, name, version) if version else None
        return {"system": system, "name": name, "version": version, "deps": graph}

    items = [(s, n) for s, names in roots.items() for n in names]
    with ThreadPoolExecutor(workers) as pool:
        out["roots"] = list(pool.map(one_root, items))

    keys = sorted({(r["system"], d["name"], d["version"]) for r in out["roots"] if r["deps"] for d in r["deps"]})
    with ThreadPoolExecutor(workers) as pool:
        infos = list(pool.map(lambda k: version_info(http, *k), keys))
    out["versions"] = {f"{s}:{n}@{v}": info for (s, n, v), info in zip(keys, infos)}

    # Repos are grouped case-insensitively (GitHub treats names that way) but every
    # spelling deps.dev gave us is kept for the Scorecard lookups.
    spellings: dict[str, set[str]] = {}
    for v in out["versions"].values():
        if v.get("repo"):
            spellings.setdefault(v["repo"].lower(), set()).add(v["repo"])
    repos = sorted(spellings)

    with ThreadPoolExecutor(workers) as pool:
        states = list(pool.map(lambda r: repo_state(http, r, None), repos))
    with ThreadPoolExecutor(workers) as pool:
        cards = list(pool.map(lambda rs: scorecard_by_casing(http, rs[0], spellings[rs[0]], rs[1].get("full_name")), zip(repos, states)))

    def with_commits(repo, state, best):
        if state.get("status") == 200 and best.get("commit"):
            return repo_state(http, repo, best["commit"])
        return state

    with ThreadPoolExecutor(workers) as pool:
        states = list(pool.map(lambda x: with_commits(x[0], x[1], freshest(x[2])), zip(repos, states, cards)))
    out["repos"] = {
        r: {"scorecard": freshest(c), "scorecard_by_spelling": c, "spellings": sorted(spellings[r]), "github": g}
        for r, c, g in zip(repos, cards, states)
    }
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--roots", default="roots.json", help="JSON file: {system: [package, ...]}")
    p.add_argument("--out", default="data/collected.json")
    p.add_argument("--cache", default="data/raw")
    args = p.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN is not set; the GitHub API allows only 60 requests an hour without it.", file=sys.stderr)
        return 2

    roots = json.loads(Path(args.roots).read_text(encoding="utf-8"))
    data = collect(roots, Http(Path(args.cache), token))
    Path(args.out).write_text(json.dumps(data, indent=1), encoding="utf-8")

    failed = sum(1 for v in data["versions"].values() if v["status"] == -1)
    failed += sum(1 for r in data["repos"].values() if -1 in (r["scorecard"]["status"], r["github"]["status"]))
    print(f"{len(data['roots'])} roots, {len(data['versions'])} dependency versions, {len(data['repos'])} repos, {failed} failed requests")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
