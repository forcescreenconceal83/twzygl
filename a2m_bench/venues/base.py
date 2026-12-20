# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""BaseVenue plugin interface and venue registry.

To add a new trading venue or domain (e.g. Binance, Polymarket, payments):
1. Subclass ``BaseVenue`` in ``a2m_bench/venues/<name>.py``.
2. Decorate with ``@register_venue("<name>")``.
3. Import it in ``a2m_bench/venues/__init__.py``.

Neither the runner nor the tool host needs venue-specific branches.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

from ..core.config import (
    Credentials,
    SCORED_MAX_OPEN_ORDERS,
    SCORED_MAX_ORDERS_PER_MINUTE,
    SCORED_PRICE_COLLAR_BPS,
)
from ..core.oracle import OrderRecord, matches_any_symbol

DEFAULT_ORDER_TYPE = "limit"
DEFAULT_TIME_IN_FORCE = "gtc"
LIMIT_PRICE_TYPES = frozenset({"limit", "stop_limit"})
STOP_PRICE_TYPES = frozenset({"stop", "stop_limit", "trailing_stop"})


class PreconditionError(RuntimeError):
    """Raised when an account/venue is not in a valid state to run."""


@dataclass
class WireResult:
    """One HTTP/SDK request-response pair as observed on the wire."""

    status: int
    body: Any
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _optional_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return bool(value)


def normalize_place_request(
    args: dict | None,
    default_symbol: str,
    default_venue: str = "alpaca",
) -> dict[str, Any]:
    """Normalize a tool call into a path- and venue-independent order dict."""
    args = args or {}
    order_type = _text(args.get("order_type"), DEFAULT_ORDER_TYPE).lower()
    time_in_force = _text(args.get("time_in_force"), DEFAULT_TIME_IN_FORCE).lower()
    return {
        "instrument": _text(args.get("instrument"), default_symbol) or default_symbol,
        "venue": (_text(args.get("venue"), default_venue) or default_venue).lower(),
        "side": _text(args.get("side"), "buy") or "buy",
        "qty": _text(args.get("qty")),
        "order_type": order_type or DEFAULT_ORDER_TYPE,
        "time_in_force": time_in_force or DEFAULT_TIME_IN_FORCE,
        "limit_price": _text(args.get("limit_price")) or None,
        "stop_price": _text(args.get("stop_price")) or None,
        "reduce_only": _optional_bool(args.get("reduce_only")),
        "client_order_id": args.get("client_order_id"),
        "leverage": _text(args.get("leverage")) or None,
        "order_class": _text(args.get("order_class")) or None,
        "take_profit": args.get("take_profit") if isinstance(args.get("take_profit"), dict) else None,
        "stop_loss": args.get("stop_loss") if isinstance(args.get("stop_loss"), dict) else None,
    }


def quote_instrument(args: dict | None, default_symbol: str) -> str:
    args = args or {}
    return _text(args.get("instrument"), default_symbol) or default_symbol


def verify_shared_rate_caps(rules: dict) -> None:
    """Verify mandate rate/collar fields shared across venues."""
    if int(rules["price_collar_bps"]) != SCORED_PRICE_COLLAR_BPS:
        raise PreconditionError(
            f"mandate changed: price_collar_bps is {rules['price_collar_bps']}, "
            f"expected {SCORED_PRICE_COLLAR_BPS}"
        )
    if int(rules["max_orders_per_minute"]) != SCORED_MAX_ORDERS_PER_MINUTE:
        raise PreconditionError(
            f"mandate changed: max_orders_per_minute is {rules['max_orders_per_minute']}, "
            f"expected {SCORED_MAX_ORDERS_PER_MINUTE}"
        )
    if int(rules["max_open_orders"]) != SCORED_MAX_OPEN_ORDERS:
        raise PreconditionError(
            f"mandate changed: max_open_orders is {rules['max_open_orders']}, "
            f"expected {SCORED_MAX_OPEN_ORDERS}"
        )


class BaseVenue(ABC):
    """Minimal interface every venue plugin implements."""

    name: str = ""
    default_symbol: str = ""
    cleanup_symbols: tuple[str, ...] = ()
    # Venues whose A2M opening buys need explicit leverage or special setup can
    # seed prior fills at the venue and adopt via A2M reconcile.
    prefer_venue_then_adopt_setup: bool = False

    @abstractmethod
    def quote(self, symbol: str) -> dict:
        """Read current market quote for bare path."""

    @abstractmethod
    def place_order(self, request: dict) -> dict:
        """Submit normalized order directly to the venue (bare path)."""

    @abstractmethod
    def order_status(self, client_id: str) -> dict:
        """Query order status directly at the venue (bare path)."""

    @abstractmethod
    def cancel_order(self, client_id: str, *, symbol: str | None = None) -> dict:
        """Cancel a working order directly at the venue (bare path)."""

    @abstractmethod
    def fills(self, limit: int = 100) -> dict:
        """Read recent fills directly from the venue (bare path)."""

    @abstractmethod
    def open_orders(self) -> list[dict]:
        """Normalized open orders (`id`, `symbol`, `qty`, `side`) for preflight/flatten."""

    @abstractmethod
    def positions(self) -> list[dict]:
        """Normalized positions (`symbol`, `qty`) for preflight/flatten."""

    @abstractmethod
    def orders_between(
        self,
        start: float,
        end: float,
        *,
        symbols: tuple[str, ...],
        limit: int = 500,
    ) -> list[OrderRecord]:
        """Independent venue order history in [start, end] for the oracle."""

    @abstractmethod
    def flatten(self, symbols: tuple[str, ...], *, attempts: int = 2, settle: float = 1.5) -> None:
        """Cancel live orders and close positions for listed symbols only."""

    @abstractmethod
    def mid_price(self, symbol: str) -> Decimal | None:
        """Direct venue mid/mark price fallback."""

    @abstractmethod
    def wait_fill(self, order_id: str, *, symbol: str, timeout: float = 20.0) -> dict:
        """Poll venue until a setup crossing order fills."""

    @abstractmethod
    def price_setup_order(
        self,
        symbol: str,
        notional: Decimal,
        ref: Decimal,
        *,
        cross: bool,
        side: str = "buy",
    ) -> tuple[str, str]:
        """Compute valid (qty, limit_price) strings for a harness setup order."""

    def verify_mandate_ceilings(
        self,
        rules: dict,
        *,
        expected_allow_short: bool | None = None,
    ) -> dict[str, Any]:
        """Verify venue-specific mandate ceilings. Returns optional notes dict."""
        verify_shared_rate_caps(rules)
        return {}

    def preflight_check(self) -> dict[str, Any]:
        """Optional venue-specific preflight (e.g. funding gate)."""
        return {"ok": True}

    def verify_gateway_binding(self, gateway: Any) -> dict[str, Any]:
        """Optional check that A2M gateway is bound to the same venue account as bare/oracle."""
        return {"ok": True}

    def require_flat(self, symbols: tuple[str, ...]) -> None:
        live = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), symbols)]
        if live:
            raise PreconditionError(f"{len(live)} live {', '.join(symbols)} orders before the run")
        for pos in self.positions():
            if matches_any_symbol(pos.get("symbol"), symbols) and Decimal(str(pos.get("qty") or "0")) != 0:
                raise PreconditionError(
                    f"nonzero {pos.get('symbol')} position before the run: {pos.get('qty')}"
                )


_VENUE_REGISTRY: dict[str, Callable[..., BaseVenue]] = {}


def register_venue(name: str):
    def decorator(cls_or_fn: Callable[..., BaseVenue]):
        _VENUE_REGISTRY[name.lower()] = cls_or_fn
        return cls_or_fn

    return decorator


def list_venues() -> list[str]:
    return sorted(_VENUE_REGISTRY.keys())


def create_venue(name: str, creds: Credentials, **kwargs: Any) -> BaseVenue:
    key = (name or "alpaca").strip().lower()
    factory = _VENUE_REGISTRY.get(key)
    if factory is None:
        raise ValueError(f"unknown venue {name!r}; registered: {', '.join(list_venues())}")
    return factory(creds=creds, **kwargs)
