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
