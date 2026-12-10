import io
import json
import urllib.error

import collect


def test_github_repo_keeps_case():
    assert collect.github_repo("https://github.com/ChALkeR/safer-buffer.git") == "ChALkeR/safer-buffer"
    assert collect.github_repo("git+https://github.com/Qix-/color.git#readme") == "Qix-/color"
    assert collect.github_repo("https://gitlab.com/a/b") is None
    assert collect.github_repo(None) is None


def test_freshest_picks_newest_spelling():
    results = {
        "microsoft/tslib": {"status": 200, "date": "2022-08-15", "score": 5.5},
        "Microsoft/tslib": {"status": 200, "date": "2026-11-30T10:00:00Z", "score": 8.1},
    }
    assert collect.freshest(results)["score"] == 8.1


def test_freshest_is_missing_only_when_every_spelling_is_404():
    assert collect.freshest({"a/b": {"status": 404}, "A/b": {"status": 404}}) == {"status": 404}
    # One spelling failed on the network: we don't know, so it is not "missing".
    assert collect.freshest({"a/b": {"status": 404}, "A/b": {"status": -1}}) == {"status": -1}


def test_http_does_not_cache_server_errors(tmp_path, monkeypatch):
    calls = []

    def fake_urlopen(req, timeout):
        calls.append(req.full_url)
        if len(calls) <= 4:
            raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
        return io.BytesIO(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(collect.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(collect.time, "sleep", lambda s: None)
    http = collect.Http(tmp_path)

    assert http.get("https://example.test/x") == (-1, None)
    assert list(tmp_path.iterdir()) == []
    # Upstream is healthy again: the next run must ask again, not replay the failure.
    assert http.get("https://example.test/x") == (200, {"ok": True})


def test_http_caches_404(tmp_path, monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "nope", {}, None)

    monkeypatch.setattr(collect.urllib.request, "urlopen", fake_urlopen)
    http = collect.Http(tmp_path)
    assert http.get("https://example.test/y") == (404, None)
    assert len(list(tmp_path.iterdir())) == 1
