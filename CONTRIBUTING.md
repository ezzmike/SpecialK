# Contributing

Use Python 3.11+ and uv. Fork, branch from main and run these checks without exchange keys.

```sh
uv sync --locked
uv run ruff format
uv run ruff check
uv run pytest -q
uv build
```

## Add a strategy

1. In [strategies.py](src/specialk/strategies.py), write a pure function accepting a Market and a cent limit. Return a mapping of side to integer cents. An empty mapping skips.
2. Add a short docstring and register the function and default limit in STRATEGIES. The CLI discovers it automatically.
3. Test boundary prices, ties, skips and cap handling with synthetic books. Include a reproducible example and limitations in the README.

Keep network access in api.py and order state in runner.py. Strategies must never read credentials or submit orders. Changes to execution require tests for uncertain responses, cancellation races and restarts. Use fake accounts and generated test keys. No real trades are needed to contribute.

Describe the behavior change, how you verified it and any failure modes. Keep patches focused. Remove account details and personal paths from examples. Contributions use the MIT license.

## Dependency reviews

After Checks passes, the merge workflow can squash a single verified Dependabot
commit into main. Eligible changes are uv patch and minor updates confined to
uv.lock and optionally pyproject.toml, or GitHub Actions patch updates confined
to pinned workflow references. The workflow reads the tested commit and file
diffs through GitHub. It runs only the policy from the default branch.

Review major upgrades, Actions minor upgrades, grouped or ambiguous updates,
and human changes manually. For conflicts or a stale branch, ask Dependabot to
rebase and wait for fresh checks. A blocked merge never bypasses branch rules.
Release tags remain maintainer-controlled.
