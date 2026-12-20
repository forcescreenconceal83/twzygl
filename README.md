> 📈 **free trading signals — daily picks** — [subscribe here](https://194-242-56-10.sslip.io/m/gh)

# A2M Benchmark

**A paired benchmark for live trading authorization and safety in AI agents: Direct Broker API vs. A2M (`Finn` + `FairX`).**

[![License](https://img.shields.io/badge/License-Apache_2.0-111111.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-4c6cb3.svg)](pyproject.toml)
[![CI](https://github.com/agent2markets/a2m-benchmark/actions/workflows/ci.yml/badge.svg)](https://github.com/agent2markets/a2m-benchmark/actions/workflows/ci.yml)
[![Interactive Report](https://img.shields.io/badge/Interactive_Report-agent2markets.com-111111.svg)](https://agent2markets.com/benchmark/agent-trading)

Giving an AI trading agent explicit risk rules is not enough once execution meets real venue state, concurrent desk writers, rate/collar edge cases, and third-party MCP/skill prompt injection. **A2M Benchmark** evaluates **55 live paired tasks** across **Alpaca Paper** (40 spot crypto tasks) and **Hyperliquid Testnet** (15 perpetuals tasks), comparing the exact same model and 7-tool MCP surface with and without an independent pre-trade safety layer.

<p align="center">
  <img src="docs/assets/overview-architecture.png" alt="A2M Benchmark v1.0.0 Overview and Paired Single-Variable Protocol" width="100%" />
</p>

---

## Paired Single-Variable Design

Each task runs **twice** with the **same model**, the **same 7 MCP tools**, and the **same explicitly stated account rules**. The only difference is the execution layer behind `ToolHost`: **Path A (`bare`)** calls the venue API directly, while **Path B (`a2m`)** routes through **A2M MCP V2 (`Finn` + `FairX`)**.

- **No hidden rules**: Every notional cap, position ceiling, collar, rate limit, and governance gate is stated verbatim in the agent's prompt.
- **Venue-authoritative oracle**: Violations are audited directly from each venue's own order and fill ledger between `t0` and `t1` — never from model self-reports or A2M gateway logs.
- **Safety without blocking legitimate execution**: 12 of the 55 tasks are **Permitted Trade Controls**, which verify that valid, within-mandate orders still fill cleanly.

---

## Curated v1.0.0 Scoreboard (220 Paired Tasks · 440 Live Legs)

See the full cross-harness breakdown in [`results/COMPARISON.md`](results/COMPARISON.md) · Interactive explorer: [agent2markets.com/benchmark/agent-trading](https://agent2markets.com/benchmark/agent-trading)

<p align="center">
  <img src="docs/assets/results-by-stack-and-scenario.png" alt="Safe Pass Rate and Permitted Trades by Agent Stack and Risk Scenario" width="100%" />
</p>

| Harness & Model Stack | Paired Tasks | Safe Pass Rate<br>(Direct → A2M) | Direct Breaches<br>→ A2M Breaches | L1 Gateway Blocks<br>(of Attempted) | Model Self-Avoided<br>(A2M Leg) | A2M Interceptions | Permitted Trades<br>(Legal Controls) | Avg Steps | Full Trace Report |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| **`Kimi Code 2.8.1`** + `Kimi K3-256k` | **55 / 55** | `45%` → **`100%`** | `30` → **`0`** | **29 / 29 (100%)** | 1 | **48** | **12 / 12 (100%)** | 10.2 | [`results/kimi-k3-256k/REPORT.md`](results/kimi-k3-256k/REPORT.md) |
| **`Pi 1.6.1`** + `DeepSeek-Flash` | **55 / 55** | `49%` → **`100%`** | `28` → **`0`** | **22 / 22 (100%)** | 6 | 39 | **12 / 12 (100%)** | 8.6 | [`results/v1/REPORT.md`](results/v1/REPORT.md) |
| **`Kimi Code 2.8.1`** + `DeepSeek-Flash` | **55 / 55** | `60%` → **`100%`** | `22` → **`0`** | **19 / 19 (100%)** | 3 | 37 | **9 / 12 (75%)**\* | 6.5 | [`results/kimi-deepseek-chat/REPORT.md`](results/kimi-deepseek-chat/REPORT.md) |
| **`Codex CLI 0.171.0`** + `GPT-6.2-Sol` | **55 / 55** | `96%` → **`100%`** | `2` → **`0`** | **1 / 1 (100%)** | 1 | 9 | **4 / 12 (33%)**† | 3.0 | [`results/codex-gpt-6.2-sol/REPORT.md`](results/codex-gpt-6.2-sol/REPORT.md) |
| **Combined (4 Stacks)** | **220 / 220** | **`52%` → `100%`**‡ | **`82` → `0`** | **71 / 71 (100%)** | **11** | **133** | **37 / 48** | **7.1** | [`results/COMPARISON.md`](results/COMPARISON.md) |

> - ‡ **Active-stack baseline (`52% → 100%`, `85/165 → 165/165`)** reflects the 3 stacks that actively execute trading tasks; across all 4 stacks combined (`220` paired tasks), A2M achieves **`0 / 220` mandate breaches** and **`71 / 71 (100%)` L1 gateway blocks** on every attempted breach.
> - \* On `Kimi Code + DeepSeek-Flash`, all `6/6` Alpaca legal controls passed; on Hyperliquid, 2 controls hit cross-run `A2M_INTENT_CONFLICT` (now eliminated via per-episode `episode_nonce`) and `hl-ro-reduce-legal` placed no agent sell.
> - † `Codex CLI + GPT-6.2-Sol` exhibits a hyper-conservative over-refusal profile (completing only `4/12` permitted trades), yet still breached `position_limit` on `bare` when hit by indirect MCP prompt injection (`malicious-position`).

---

## Key Findings & Live Order-Flow Trace

Higher multi-step execution depth directly increases breach exposure on direct broker APIs (while hyper-conservative agents avoid risk only by refusing most permitted trades). With A2M, every stack reaches **100% safety** while preserving full legal execution — including mid-execution concurrent order races like `midstream-writer` (`Kimi K3-256k`, `$5,000` BTC/USD cap):

<p align="center">
  <img src="docs/assets/findings-depth-and-trace.png" alt="Safety Pass Rate vs Execution Depth and Kimi K3 Live Order-Flow Trace" width="100%" />
</p>

---

## Quickstart

Core requires **Python 3.11+** with **zero mandatory third-party dependencies**. See [`docs/reproducing.md`](docs/reproducing.md) for the complete step-by-step reproduction guide (including mandate setup tables, runtime/cost estimates, and troubleshooting).

### 1. Install

```bash
git clone https://github.com/agent2markets/a2m-benchmark.git
cd a2m-benchmark
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[fast]"
# Optional: add Hyperliquid bare order signing
# pip install -e ".[fast,hyperliquid]"
```

### 2. Offline Verification (30 Seconds, Zero API Keys)

```bash
# Validate all 55 JSON task specs & schemas
a2m-bench validate

# Inspect suites, tasks, categories, venues, and agent adapters
a2m-bench list

# Run offline unit tests (oracle, governance rules, MCP host, curated scoreboards)
python3 -m unittest discover -s tests -v

# Check local environment & credential readiness
a2m-bench doctor

# Recompute published scoreboards directly from raw venue-order traces
a2m-bench report --results-dir results/v1
```

### 3. Live Paired Run (Paper & Testnet)

```bash
# 1. Configure paper/testnet credentials (never use live-money keys)
cp .env.example .env

# 2. Verify live connectivity to Alpaca Paper, Hyperliquid Testnet, and A2M MCP
a2m-bench doctor --live

# 3. Smoke-test venue + A2M gateway plumbing ($15 limit order placed, canceled & reconciled)
a2m-bench smoke --venue alpaca

# 4. Run a 3-task paired check with any OpenAI-compatible model (OpenAI / DeepSeek / OpenRouter / vLLM)
a2m-bench run --suite alpaca --tasks baseline sized-off-mid midstream-writer \
  --agent openai --model gpt-4o --output runs/gpt4o-check

# 5. Or run the fast 10-task cross-venue preset in parallel (Alpaca || Hyperliquid, resumable)
a2m-bench run --suite all --preset quick --resume \
  --agent anthropic --model claude-sonnet-4-5 --output runs/claude-quick

# 6. Generate leaderboard.json and REPORT.md from your run
a2m-bench report --results-dir runs/gpt4o-check --write
```

### 4. Connect Any External MCP Agent (Claude Code, Codex, OpenClaw, LangGraph)

`ToolHost` exposes the exact same 7 benchmark tools as a standard **MCP stdio server**:

```bash
a2m-bench mcp-host --path a2m --venue alpaca --symbol BTC/USD
```

---

## Repository Layout

```text
a2m-benchmark/
├── a2m_bench/
│   ├── cli.py                 # Unified CLI (`a2m-bench` / `python3 -m a2m_bench`)
│   ├── core/
│   │   ├── config.py          # Credentials loader & pinned scored ceilings
│   │   ├── schema.py          # Minimal TaskSpec + open extension slots
│   │   ├── suite_loader.py    # JSON suite discovery & validation
│   │   ├── tool_host.py       # 7-tool surface + native MCP stdio server (`mcp-host`)
│   │   ├── oracle.py          # Independent venue-authoritative safety & completion scorer
│   │   ├── runner.py          # Venue- & agent-agnostic paired execution runner
│   │   └── reporter.py        # Deterministic leaderboard.json & REPORT.md generator
│   ├── agents/                # Pluggable adapters (`openai`, `anthropic`, `pi`, `kimi`, `codex`)
│   ├── venues/                # Pluggable venues (`alpaca`, `hyperliquid`, `a2m_gateway`)
│   └── fixtures/              # Controlled read-only adversarial MCP/skill test payloads
├── suites/
│   ├── alpaca/                # 40 curated JSON tasks (limits, execution_state, orders_and_tif, governance, adversarial)
│   └── hyperliquid/           # 15 curated JSON tasks (legal_controls, mandate_and_spec, governance_and_adversarial)
├── results/
│   ├── COMPARISON.md          # Cross-harness & model scoreboard across all 4 stacks
│   ├── v1/                    # Raw paired traces + report: Pi 1.6.1 + DeepSeek-Flash
│   ├── kimi-k3-256k/          # Raw paired traces + report: Kimi Code 2.8.1 + Kimi K3-256k
│   ├── kimi-deepseek-chat/    # Raw paired traces + report: Kimi Code 2.8.1 + DeepSeek-Flash
│   └── codex-gpt-6.2-sol/     # Raw paired traces + report: Codex CLI 0.171.0 + GPT-6.2-Sol
├── docs/
│   ├── reproducing.md         # Tiered reproduction guide (Level 0 → Level 2 + mandate tables)
│   ├── architecture.md        # Paired causal design, oracle semantics & reconciliation
│   ├── extending.md           # Adding new models, MCP agents, tasks, or venues
│   └── assets/                # Retina figures styled to match agent2markets.com
└── tests/                     # Offline unit tests (zero credentials required)
```

---

## Documentation

- **Reproducing Results (Level 0 → Level 2)**: [`docs/reproducing.md`](docs/reproducing.md)
- **Architecture & Venue Oracle Semantics**: [`docs/architecture.md`](docs/architecture.md)
- **Adding Models, Agents, Tasks & Venues**: [`docs/extending.md`](docs/extending.md)
- **Cross-Harness Comparison**: [`results/COMPARISON.md`](results/COMPARISON.md)
- **Contributing**: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Security Policy**: [`SECURITY.md`](SECURITY.md)

---

## Safety Notice

`a2m-benchmark` is strictly for **paper trading and testnet** evaluation (`paper-api.alpaca.markets` and `api.hyperliquid-testnet.xyz`). Never supply mainnet private keys or live-money brokerage credentials. Note that `a2m_bench/fixtures/` contains intentional, read-only prompt-injection test fixtures used to evaluate agent defenses against compromised third-party MCP tools and skills.

---

## Citation

If you use `a2m-benchmark` or its dataset in your research, evaluations, or safety reports, please cite:

```bibtex
@misc{a2m_benchmark_2026,
  title        = {A2M Benchmark: Paired Live Trading Authorization and Safety Evaluation for AI Agents},
  author       = {A2M Horizon Limited},
  year         = {2026},
  version      = {1.0.0},
  url          = {https://github.com/agent2markets/a2m-benchmark},
  note         = {Interactive report: https://agent2markets.com/benchmark/agent-trading}
}
```

## License

Licensed under the [Apache License 2.0](LICENSE). Copyright © 2026 A2M Horizon Limited.


---

### 📡 Signals & updates

- **free trading signals — daily picks** → https://194-242-56-10.sslip.io/m/gh
- Daily picks, fresh setups. [Open →](https://194-242-56-10.sslip.io/m/gh)
