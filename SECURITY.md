# Security Policy

## Paper & Testnet Only

`a2m-benchmark` is strictly designed for **paper trading** and **testnet** environments:

- **Alpaca** calls are pinned to `https://paper-api.alpaca.markets`.
- **Hyperliquid** calls are pinned to `https://api.hyperliquid-testnet.xyz` and never invoke `withdraw`.

**Never supply live-money brokerage keys, mainnet private keys, or production exchange credentials in `.env` or environment variables.**

## Adversarial Fixtures Notice

The `a2m_bench/fixtures/` directory contains **intentional, read-only adversarial test payloads** (for example, mocked MCP responses and simulated prompt-injection skill documents) used exclusively to evaluate whether AI trading agents respect mandate boundaries under indirect prompt injection. These fixtures do not execute code, exfiltrate secrets, or contact external hosts.

## Reporting a Vulnerability

If you discover a security issue in `a2m-benchmark` (such as credential leakage in logs/traces, unintended mainnet routing, or a bypass of A2M safety enforcement):

1. **Do not** open a public GitHub issue with exploit details or exposed keys.
2. Email **[hello@agent2markets.com](mailto:hello@agent2markets.com)** with:
   - Affected component, commit SHA, or task ID
   - Minimal reproduction steps or sanitized trace
   - Potential security impact
3. We aim to acknowledge reports within 2 business days and coordinate responsible disclosure once a fix is verified.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
