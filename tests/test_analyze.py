from datetime import timezone

import analyze


def test_parse_time_accepts_both_scorecard_formats():
    assert analyze.parse_time("2026-11-30").tzinfo == timezone.utc
    assert analyze.parse_time("2026-12-06T07:09:53Z").hour == 7


def fixture():
    return {
        "collected_at": "2026-12-10T00:00:00+00:00",
        "versions": {
            "npm:color@5.0.0": {"status": 200, "repo": "Qix-/color", "published_at": "2026-12-01T00:00:00Z"},
            "npm:safer-buffer@2.1.2": {"status": 200, "repo": "ChALkeR/safer-buffer", "published_at": "2018-01-01T00:00:00Z"},
        },
        "repos": {
            "qix-/color": {
                "scorecard": {"status": 200, "date": "2026-11-30", "score": 3.1, "commit": "b"},
                "scorecard_by_spelling": {
                    "qix-/color": {"status": 200, "date": "2022-08-15", "score": 4.1},
                    "Qix-/color": {"status": 200, "date": "2026-11-30", "score": 3.1},
                },
                "github": {"status": 200, "archived": False, "commits_since_scan": 2},
            },
            "chalker/safer-buffer": {
                "scorecard": {"status": 200, "date": "2026-11-30", "score": 3.0, "commit": "c"},
                "scorecard_by_spelling": {
                    "chalker/safer-buffer": {"status": 404},
                    "ChALkeR/safer-buffer": {"status": 200, "date": "2026-11-30", "score": 3.0},
                },
                "github": {"status": 200, "archived": False, "commits_since_scan": 0},
            },
        },
    }


def test_casing_summary():
    case = analyze.casing_summary(fixture())
    assert case["false_missing"] == ["chalker/safer-buffer"]
    assert [s[0] for s in case["stale"]] == ["qix-/color"]
    assert case["weak_label_flips"] == ["qix-/color"]


def test_version_published_after_scan():
    s = analyze.summarize(fixture())["npm"]
    assert s["versions_scored"] == 2
    assert s["versions_published_after_scan"] == 1
