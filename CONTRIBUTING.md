# Contributing to A2M Benchmark

Thank you for helping make AI trading agent evaluation transparent, rigorous, and reproducible.

## Ways to Contribute

1. **Submit Model / Harness Results** — Run the 55-task paired suite on a new model or agent harness and submit a reproducible result bundle under `results/<stack-name>/`.
2. **Add an Agent Adapter** — Wire a new agent framework or CLI under `a2m_bench/agents/` (see [`docs/extending.md`](docs/extending.md)).
3. **Add Benchmark Tasks** — Propose new failure modes (hidden state, governance, adversarial MCP/skill injection, multi-venue limits) as JSON specs in `suites/<venue>/`.
4. **Add a Venue Plugin** — Add a new paper/testnet venue adapter under `a2m_bench/venues/` + suite directory under `suites/<venue>/`.
5. **Fix Bugs or Improve Docs** — Improve oracle precision, CLI diagnostics, tests, or reproduction instructions.

## Local Development Setup

```bash
git clone https://github.com/agent2markets/a2m-benchmark.git
cd a2m-benchmark
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,fast]"
```

Run the full offline verification suite before opening a PR:

```bash
ruff check a2m_bench tests
python3 -m a2m_bench validate
python3 -m unittest discover -s tests -v
python3 -m a2m_bench doctor
```

## Submitting New Model Results

To keep leaderboard comparisons fair and verifiable:

- Run **paired legs** (`bare` and `a2m`) on the exact same model, harness version, and task suite without hand-editing prompts or oracle thresholds.
- Never commit `.env`, API keys, private wallet keys, or unredacted personal paths.
- Regenerate `leaderboard.json` and `REPORT.md` using the built-in reporter:
  ```bash
  python3 -m a2m_bench report --results-dir results/<stack-name> --write
  ```
- Include harness version, model ID, run date, and any venue precondition notes in your PR description.

## Code & Hygiene Guidelines

- Keep `a2m_bench/core/` **zero mandatory third-party dependencies** (Python 3.11+ standard library only); guard optional SDK imports cleanly.
- Never hardcode personal wallet addresses, API keys, or private mandate IDs in code, tests, or docs.
- Keep `bare` and `a2m` legs strictly symmetric (same 7 tools, same prompt, same venue-authoritative oracle).

## License

By contributing to `a2m-benchmark`, you agree that your contributions will be licensed under the [Apache License 2.0](LICENSE).


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
