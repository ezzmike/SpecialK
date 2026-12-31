"""Merge only a single signed Dependabot update at its tested commit."""

import json
import os
import re
import subprocess
from pathlib import Path

BOT = "dependabot[bot]"
UPDATE = re.compile(r"Bump (\S+) from v?(\d+\.\d+\.\d+) to v?(\d+\.\d+\.\d+)")
PIN = re.compile(r"[-+]\s*(?:- )?uses: ([\w./-]+)@[a-f0-9]{40}\s+# v?(\d+\.\d+\.\d+)")


def eligible(repo, sha, pr, commit, files):
    if not (
        pr["state"] == "open"
        and not pr["draft"]
        and pr["user"]["login"] == BOT
        and pr["head"]["repo"]["full_name"] == pr["base"]["repo"]["full_name"] == repo
        and pr["base"]["ref"] == "main"
        and pr["head"]["sha"] == sha == commit["sha"]
        and pr["commits"] == 1
        and (commit["author"] or {}).get("login") == BOT
        and (commit["committer"] or {}).get("login") == "web-flow"
        and commit["commit"]["verification"]["verified"]
        and pr["changed_files"] == len(files) > 0
        and all(f["status"] == "modified" for f in files)
    ):
        return False
    message = commit["commit"]["message"]
    match = UPDATE.fullmatch(message.partition("\n")[0])
    if not match:
        return False
    name, old, new = match.groups()
    before, after = (tuple(map(int, version.split("."))) for version in (old, new))
    if before >= after or before[0] != after[0]:
        return False
    level = "patch" if before[1] == after[1] else "minor"
    if re.findall(r"^\s*update-type: (.+)$", message, re.M) != [f"version-update:semver-{level}"]:
        return False
    branch = pr["head"]["ref"]
    if branch.startswith("dependabot/uv/"):
        paths = {f["filename"] for f in files}
        return "uv.lock" in paths <= {"uv.lock", "pyproject.toml"}
    if level != "patch" or not branch.startswith("dependabot/github_actions/"):
        return False
    for f in files:
        if not re.fullmatch(r"\.github/workflows/[\w.-]+\.ya?ml", f["filename"]):
            return False
        lines = [s for s in f.get("patch", "").splitlines() if s.startswith(("+", "-"))]
        if not lines or len(lines) != f["changes"] or f["additions"] != f["deletions"]:
            return False
        for line in lines:
            pin = PIN.fullmatch(line)
            if not pin or pin.groups() != (name, old if line.startswith("-") else new):
                return False
    return True


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    run = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["workflow_run"]
    if len(run["pull_requests"]) != 1:
        print("No unique PR. Manual review required.")
        return
    number = int(run["pull_requests"][0]["number"])
    sha = run["head_sha"]

    def api(path, *args):
        return json.loads(subprocess.check_output(["gh", "api", f"repos/{repo}/{path}", *args]))

    path = f"pulls/{number}"
    pr = api(path)
    if not eligible(repo, sha, pr, api(f"commits/{sha}"), api(f"{path}/files")):
        print(f"PR #{number} requires manual review or is no longer current.")
        return
    # Atomic head check. GitHub applies branch rules at merge time, with no admin override.
    result = api(f"{path}/merge", "-X", "PUT", "-f", "merge_method=squash", "-f", f"sha={sha}")
    if not result["merged"]:
        raise SystemExit("Merge blocked. Review the PR and required checks.")
    print(f"Merged #{number} as {result['sha']}")


if __name__ == "__main__":
    main()
