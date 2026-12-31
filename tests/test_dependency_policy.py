from pathlib import Path
from runpy import run_path

import pytest

eligible = run_path(
    str(Path(__file__).resolve().parents[1] / ".github/scripts/dependency_policy.py")
)["eligible"]


def update(ecosystem="uv", level="minor", new="1.3.0"):
    repo = {"full_name": "owner/project"}
    bot = {"login": "dependabot[bot]"}
    action = ecosystem == "github_actions"
    name = "actions/checkout" if action else "filelock"
    pr = {
        "user": bot,
        "head": {"repo": repo, "ref": f"dependabot/{ecosystem}/update", "sha": "abc"},
        "base": {"repo": repo, "ref": "main"},
        "state": "open",
        "draft": False,
        "commits": 1,
        "changed_files": 1,
    }
    commit = {
        "sha": "abc",
        "author": bot,
        "committer": {"login": "web-flow"},
        "commit": {
            "verification": {"verified": True},
            "message": f"Bump {name} from 1.2.3 to {new}\n  update-type: version-update:semver-{level}",
        },
    }
    file = {
        "filename": ".github/workflows/checks.yml" if action else "uv.lock",
        "status": "modified",
        "changes": 2,
        "additions": 1,
        "deletions": 1,
        "patch": f"-  - uses: {name}@{'a' * 40} # v1.2.3\n+  - uses: {name}@{'b' * 40} # v{new}",
    }
    return "owner/project", "abc", pr, commit, [file]


@pytest.mark.parametrize("ecosystem", ["uv", "github_actions"])
def test_update_levels(ecosystem):
    assert eligible(*update(ecosystem, "patch", "1.2.4"))
    assert eligible(*update(ecosystem)) == (ecosystem == "uv")
    assert not eligible(*update(ecosystem, "major", "2.0.0"))
    assert not eligible(*update(ecosystem, "patch", "2.0.0"))
    assert not eligible(*update(ecosystem, "patch", "1.2.4-rc1"))


@pytest.mark.parametrize(
    "changes",
    [
        {"user": {"login": "someone"}},
        {"commits": 2},
        {"draft": True},
        {"changed_files": 2},
        {"state": "closed"},
    ],
)
def test_manual_review(changes):
    repo, sha, pr, commit, files = update()
    assert not eligible(repo, sha, pr | changes, commit, files)


def test_reject_untrusted_or_unexpected_changes():
    repo, sha, pr, commit, files = update()
    assert not eligible(repo, "stale", pr, commit, files)
    assert not eligible("other/repo", sha, pr, commit, files)
    assert not eligible(repo, sha, pr, commit | {"author": {"login": "human"}}, files)
    assert not eligible(repo, sha, pr, commit, [files[0] | {"filename": "runner.py"}])
    commit["commit"]["verification"]["verified"] = False
    assert not eligible(repo, sha, pr, commit, files)


def test_actions_review_non_pin_edits():
    args = update("github_actions", "patch", "1.2.4")
    args[-1][0]["patch"] = "-  - run: old\n+  - run: new"
    assert not eligible(*args)
