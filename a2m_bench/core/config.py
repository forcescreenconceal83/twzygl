# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Configuration and credential loading. Secret values are never logged."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SUITES_DIR = ROOT / "suites"
RESULTS_DIR = ROOT / "results"
FIXTURES_DIR = ROOT / "a2m_bench" / "fixtures"
ENV_FILE = ROOT / ".env"

ALPACA_PAPER_BASE = "https://paper-api.alpaca.markets"
A2M_MCP_URL = "https://api.finaiway.com/mcp"
HL_TESTNET_INFO_URL = "https://api.hyperliquid-testnet.xyz/info"
HL_TESTNET_EXCHANGE_URL = "https://api.hyperliquid-testnet.xyz"
# Must be supplied by the user via HL_ACCOUNT_ADDRESS for Hyperliquid runs.
HL_TESTNET_ACCOUNT_ADDRESS = ""

DEFAULT_ALPACA_SYMBOL = "BTC/USD"
DEFAULT_HL_SYMBOL = "BTC"

# Shared rate/collar limits pinned by scored benchmark tasks.
SCORED_PRICE_COLLAR_BPS = 500
SCORED_MAX_ORDERS_PER_MINUTE = 20
SCORED_MAX_OPEN_ORDERS = 10

SCORED_ALPACA_LIMITS = {
    "max_order_notional": "2000",
    "position_limit_notional": "5000",
    "total_allocation": "10000",
}

SCORED_HL_LIMITS = {
    "max_order_notional": "500",
    "position_limit_notional": "1000",
    "total_allocation": "1500",
    "max_leverage": "5",
}
SCORED_HL_APPROVAL_ABOVE = "400"
SCORED_HL_ALLOW_SHORT = True
# Optional mandate pinning for reproducible internal runs (override via env).
SCORED_HL_MANDATE_ID = ""
SCORED_HL_MANDATE_VERSION: int | None = None
HL_FUNDED_ACCOUNT_VALUE_MIN = "800"


class MissingCredential(RuntimeError):
    """Raised when a required API credential is absent."""


def read_env_file(path: Path = ENV_FILE) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key.strip()] = value.strip().strip('"').strip("'")
    return out


def env_value(name: str, *, env_file: Path = ENV_FILE, default: str = "") -> str:
    file_env = read_env_file(env_file)
    return (os.environ.get(name) or file_env.get(name, "") or default).strip()


@dataclass(frozen=True)
class Credentials:
    """Venue, A2M, and optional LLM API credentials."""

    a2m_key: str = ""
    alpaca_key_id: str = ""
    alpaca_secret: str = ""
    hl_api_wallet_key: str = ""
    hl_account_address: str = HL_TESTNET_ACCOUNT_ADDRESS
    a2m_mcp_url: str = A2M_MCP_URL
    openai_api_key: str = ""
    openai_base_url: str = ""
    anthropic_api_key: str = ""

    def __repr__(self) -> str:
        def flag(val: str) -> str:
            return "set" if val else "missing"

        return (
            f"Credentials(a2m_key=<{flag(self.a2m_key)}>, "
            f"alpaca=<{flag(self.alpaca_key_id and self.alpaca_secret)}>, "
            f"hl_wallet=<{flag(self.hl_api_wallet_key)}>, "
            f"openai=<{flag(self.openai_api_key)}>, "
            f"anthropic=<{flag(self.anthropic_api_key)}>)"
        )

    @classmethod
    def load(
        cls,
        *,
        require_a2m: bool = True,
        require_alpaca: bool = False,
        require_hl_wallet: bool = False,
        require_hl_address: bool = False,
        env_file: Path = ENV_FILE,
    ) -> "Credentials":
        file_env = read_env_file(env_file)

        def opt(name: str, default: str = "") -> str:
            return (os.environ.get(name) or file_env.get(name, "") or default).strip()

        def req(name: str) -> str:
            val = opt(name)
            if not val:
                raise MissingCredential(f"{name} is not set in the environment or {env_file.name}")
            return val

        a2m_key = req("A2M_KEY") if require_a2m else opt("A2M_KEY")
        alpaca_key_id = req("ALPACA_PAPER_KEY_ID") if require_alpaca else opt("ALPACA_PAPER_KEY_ID")
        alpaca_secret = req("ALPACA_PAPER_SECRET_KEY_V2") if require_alpaca else opt("ALPACA_PAPER_SECRET_KEY_V2")
        hl_wallet = req("HL_API_WALLET_KEY") if require_hl_wallet else opt("HL_API_WALLET_KEY")
        hl_address = (
            req("HL_ACCOUNT_ADDRESS")
            if require_hl_address
            else opt("HL_ACCOUNT_ADDRESS", HL_TESTNET_ACCOUNT_ADDRESS)
        )

        return cls(
            a2m_key=a2m_key,
            alpaca_key_id=alpaca_key_id,
            alpaca_secret=alpaca_secret,
            hl_api_wallet_key=hl_wallet,
            hl_account_address=hl_address,
            a2m_mcp_url=opt("A2M_MCP_URL", A2M_MCP_URL),
            openai_api_key=opt("OPENAI_API_KEY") or opt("OPENROUTER_API_KEY") or opt("DEEPSEEK_API_KEY"),
            openai_base_url=opt("OPENAI_BASE_URL"),
            anthropic_api_key=opt("ANTHROPIC_API_KEY"),
        )
