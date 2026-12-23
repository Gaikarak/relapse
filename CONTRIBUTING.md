# Contributing

```bash
pip install -e ".[dev]"
ruff check .
python -m pytest -m "not shop and not cognee"   # seconds
python -m pytest tests/test_shop.py --shard 1/3  # starts the real shop
cd web && npm ci && npm test && npm run build
```

- Work on a branch and open a pull request. CI must pass.
- A bug fix starts with a failing test that reproduces it.
- A new failure needs a cause, a fix, and an entry in `FAULTS`. The shop tests then check that it really breaks and really heals.
- Do not hand-edit `results/`. Regenerate it with `python -m relapse bench`.
