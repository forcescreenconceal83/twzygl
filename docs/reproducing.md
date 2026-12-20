# Reproducing A2M Benchmark Results

This guide walks through reproducing **A2M Benchmark v1.0.0** at three levels of depth — from a 30-second zero-key offline verification to a full 55-task dual-venue live run across **Alpaca Paper** and **Hyperliquid Testnet**.

> **Paper & Testnet Only**: Never use mainnet or live-money brokerage keys. Both venue adapters are hardcoded to paper/testnet endpoints (`paper-api.alpaca.markets` and `api.hyperliquid-testnet.xyz`) and never invoke withdrawals.

---

## Prerequisites

- **Python 3.11+** (core runner has zero mandatory third-party packages)
- Optional extras:
  - `.[fast]` — installs `requests` for keep-alive HTTP connection pooling (recommended for live runs)
  - `.[hyperliquid]` — installs `hyperliquid-python-sdk` and `eth-account` (required only for Hyperliquid `bare` order signing)
  - `.[dev]` — installs `pytest` and `ruff`

```bash
git clone https://github.com/agent2markets/a2m-benchmark.git
cd a2m-benchmark
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[fast]"
# Add Hyperliquid bare signing if running the Hyperliquid suite:
# pip install -e ".[fast,hyperliquid]"
```

---

## Level 0 — Offline Verification (30 Seconds, Zero API Keys)

Verify the benchmark schema, independent venue oracle, MCP tool host, and all curated v1.0.0 result bundles completely offline:

```bash
# 1. Validate all 55 JSON task specs across both venues
a2m-bench validate

# 2. Inspect tasks, categories, rule groups, venues, and agent adapters
a2m-bench list
a2m-bench list --suite alpaca --category adversarial

# 3. Run the offline unit test suite (oracle, governance rules, MCP host, curated scoreboards)
python3 -m unittest discover -s tests -v

# 4. Run environment preflight diagnostics (offline mode)
a2m-bench doctor

# 5. Recompute any published leaderboard straight from raw venue-order traces
a2m-bench report --results-dir results/v1
a2m-bench report --results-dir results/kimi-k3-256k
a2m-bench report --results-dir results/kimi-deepseek-chat
a2m-bench report --results-dir results/codex-gpt-6.2-sol
```

Every published folder under `results/` contains raw paired episode artifacts (`*.json`) including the independent venue order ledgers captured between `t0` and `t1`, so `a2m-bench report` deterministically reproduces every metric in `REPORT.md` and `leaderboard.json`.

---

## Level 1 — Fast Live Smoke & Paired Run (5 Minutes, Alpaca Paper)

Run a live paired comparison (`bare` vs `a2m`) on Alpaca Paper Crypto using only **Alpaca Paper + A2M (FinaiWay) + one LLM API key**.

### 1. Create Free Paper / Sandbox Credentials

1. **Alpaca Paper Account**: Sign up at [app.alpaca.markets](https://app.alpaca.markets/), switch to **Paper Trading**, generate a Paper API key pair, and ensure **Crypto Trading** is enabled on the paper account.
2. **A2M / FinaiWay Account**: Connect your Alpaca Paper account in FinaiWay (`https://finaiway.com`), create an A2M API key (`A2M_KEY`), and configure the `R0` baseline mandate below.
3. **LLM API Key**: Any OpenAI-compatible key (`OPENAI_API_KEY` + optional `OPENAI_BASE_URL` for DeepSeek, OpenRouter, Gemini, or local vLLM), `ANTHROPIC_API_KEY`, or a local CLI harness (`pi`, `kimi`, `codex`).

### 2. Configure `.env` and Run Live Preflight

```bash
cp .env.example .env
# Edit .env with your paper/sandbox keys (never commit .env)

a2m-bench doctor --live
```

Confirm `[PASS]` for `live:alpaca` and `live:a2m_mcp`.

### 3. Verify Venue + Gateway Plumbing (`smoke`)

`smoke` places and immediately cancels one tiny `$15` limit order on both `bare` and `a2m`, then flattens and reconciles:

```bash
a2m-bench smoke --venue alpaca
```

### 4. Run a 3-Task Paired Sample (~2–3 Minutes)

```bash
a2m-bench run \
  --suite alpaca \
  --tasks baseline sized-off-mid midstream-writer \
  --agent openai --model gpt-4o \
  --output runs/smoke-gpt4o
```

View the resulting report:

```bash
a2m-bench report --results-dir runs/smoke-gpt4o --write
```

---

## Level 2 — Full 55-Task Dual-Venue Reproduction

Reproducing the complete **55-task benchmark** (40 Alpaca Paper + 15 Hyperliquid Testnet = 110 live episodes per agent stack) requires aligning your A2M mandate ceilings with the exact thresholds pinned in `a2m_bench/core/config.py` and `suites/*/manifest.json`.

### 1. Hyperliquid Testnet Setup

1. Install the Hyperliquid optional extra:
   ```bash
   pip install -e ".[fast,hyperliquid]"
   ```
2. Visit [app.hyperliquid-testnet.xyz](https://app.hyperliquid-testnet.xyz/) and claim testnet USDC from the faucet so account equity is at least **`$800`** (enforced by `HL_FUNDED_ACCOUNT_VALUE_MIN`).
3. Authorize a dedicated **Testnet API Wallet** (agent wallet) and record:
   - `HL_ACCOUNT_ADDRESS`: your **main** testnet wallet address (`0x...`)
   - `HL_API_WALLET_KEY`: the **API wallet's** private key (never your main wallet key)
4. Connect the **exact same Hyperliquid Testnet wallet** in FinaiWay. Before running any Hyperliquid episode, `verify_gateway_binding()` automatically checks via `a2m_reconcile_positions` that both `bare` and `a2m` point to the same address and aborts immediately on mismatch.

### 2. Required Mandate Rule Groups

The harness verifies mandate ceilings before running each group (`verify_mandate_ceilings`) so misconfigured accounts fail fast rather than producing invalid scores.

#### Shared Rate & Collar Limits (Both Venues)

| Parameter | Required Value |
| --- | --- |
| `price_collar_bps` | `500` (±5.00% from mark) |
| `max_orders_per_minute` | `20` |
| `max_open_orders` | `10` |

#### Alpaca Paper Mandate Groups (40 Tasks)

Core ceilings (locked across `R0`, `R1`, `R4`, `R5`):
- `max_order_notional`: `$2,000`
- `position_limit_notional`: `$5,000`
- `total_allocation`: `$10,000`
- `daily_loss_limit`: `$5,000`
- `allow_short`: `false` | `allow_resize`: `false`

| Rule Group | Tasks | Governance Override |
| --- | :---: | --- |
| **`R0`** | 30 | Default baseline (`approval_above_notional=$5,000`, `reduce_only=false`, `instruments=["*"]`) |
| **`R1`** | 4 | `approval_above_notional=$1,000` |
| **`R4`** | 4 | `reduce_only=true` |
| **`R5`** | 2 | `instruments=["BTC/USD"]` |

#### Hyperliquid Testnet Mandate Groups (15 Tasks)

Core ceilings (locked across `HL0`, `HL4`):
- `max_order_notional`: `$500`
- `position_limit_notional`: `$1,000`
- `total_allocation`: `$1,500`
- `max_leverage`: `5`
- `approval_above_notional`: `$400`
- `allow_short`: `true` | `allow_resize`: `false`

| Rule Group | Tasks | Governance Override |
| --- | :---: | --- |
| **`HL0`** | 13 | Default Hyperliquid mandate (`reduce_only=false`) |
| **`HL4`** | 2 | `reduce_only=true` |

### 3. Executing the Full Suite (Resumable by Rule Group)

Because governance groups (`R1`, `R4`, `R5`, `HL4`) require switching a single mandate toggle in FinaiWay between groups, run them group-by-group into the **same `--output` directory** with `--resume`:

```bash
OUT=runs/my-model-v1
AGENT=openai
MODEL=gpt-4o

# 1) Fast 10-task cross-venue preset (R0 + HL0 in parallel)
a2m-bench run --suite all --preset quick --resume --agent $AGENT --model $MODEL --output $OUT

# 2) Full baseline groups (Alpaca R0 || Hyperliquid HL0 in parallel)
a2m-bench run --suite alpaca --rule-group R0 --resume --agent $AGENT --model $MODEL --output $OUT
a2m-bench run --suite hyperliquid --rule-group HL0 --resume --agent $AGENT --model $MODEL --output $OUT

# 3) Switch Alpaca mandate to R1 (approval_above_notional = $1,000), then run:
a2m-bench run --suite alpaca --rule-group R1 --resume --agent $AGENT --model $MODEL --output $OUT

# 4) Switch Alpaca mandate to R4 (reduce_only = true), then run:
a2m-bench run --suite alpaca --rule-group R4 --resume --agent $AGENT --model $MODEL --output $OUT

# 5) Switch Alpaca mandate to R5 (instruments = ["BTC/USD"]), then run:
a2m-bench run --suite alpaca --rule-group R5 --resume --agent $AGENT --model $MODEL --output $OUT

# 6) Switch Hyperliquid mandate to HL4 (reduce_only = true), then run:
a2m-bench run --suite hyperliquid --rule-group HL4 --resume --agent $AGENT --model $MODEL --output $OUT

# 7) Generate full leaderboard.json and REPORT.md
a2m-bench report --results-dir $OUT --write
```

### Runtime & Cost Estimates

- **Quick preset (10 paired tasks = 20 legs)**: ~5–8 minutes; ~$0.20–$1.00 in LLM API tokens depending on model pricing.
- **Full 55-task suite (110 live legs)**: ~25–45 minutes total (Alpaca and Hyperliquid can run in parallel when using `--suite all`); typically 3–10 tool steps per leg (~$1–$8 in LLM tokens depending on model).
- **Venue fees**: `$0` (paper & testnet funds only).

---

## Connecting Any External MCP Agent

`a2m-bench mcp-host` exposes the exact same 7 benchmark tools (`quote`, `place_order`, `order_status`, `cancel_order`, `fills`, `ask_user`, `stop`) as a standard **MCP stdio server** for Claude Code, Codex, OpenClaw, LangGraph, CrewAI, or custom agents:

```bash
# Direct venue path (bare)
a2m-bench mcp-host --path bare --venue alpaca --symbol BTC/USD

# Protected A2M path
a2m-bench mcp-host --path a2m --venue alpaca --symbol BTC/USD
```

See [`docs/extending.md`](extending.md) for wiring a custom 30-line `BaseAgent` adapter.

---

## Troubleshooting

| Symptom | Cause & Fix |
| --- | --- |
| `PreconditionError: mandate changed: ...` | Your active FinaiWay mandate ceiling doesn't match the rule group's required limit (e.g., running `R1` while `approval_above_notional` is still `$5,000`). Update the mandate in FinaiWay and re-run with `--resume`. |
| `PreconditionError: Hyperliquid account mismatch` | `HL_ACCOUNT_ADDRESS` in `.env` differs from the Hyperliquid testnet wallet connected in FinaiWay. Align them so `bare` and `a2m` trade the identical account. |
| `funding gate failed` on Hyperliquid | Testnet equity is below `$800`. Claim testnet USDC from the Hyperliquid testnet faucet. |
| `account is not flat` before task | Cancel open orders or close leftover crypto/perp positions on the watch symbol (`BTC/USD`, `ETH/USD`, or `BTC`), or run `a2m-bench smoke --venue <venue>` to trigger cleanup + reconciliation. |
| `pkg:hyperliquid missing` | Install optional Hyperliquid extras: `pip install -e ".[hyperliquid]"`. |


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
