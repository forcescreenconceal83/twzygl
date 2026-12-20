# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Venue plugins and A2M gateway."""
from .a2m_gateway import A2MGateway, McpClient, a2m_place_arguments, reconcile_is_unsettled
from .alpaca import AlpacaClient, AlpacaVenue, alpaca_submit_body, order_record_from_alpaca
from .base import (
    BaseVenue,
    PreconditionError,
    WireResult,
    create_venue,
    list_venues,
    normalize_place_request,
    quote_instrument,
    register_venue,
)
from .hyperliquid import (
    HyperliquidInfoClient,
    HyperliquidTradingClient,
    HyperliquidVenue,
    order_record_from_hyperliquid,
)

__all__ = [
    "A2MGateway",
    "AlpacaClient",
    "AlpacaVenue",
    "BaseVenue",
    "HyperliquidInfoClient",
    "HyperliquidTradingClient",
    "HyperliquidVenue",
    "McpClient",
    "PreconditionError",
    "WireResult",
    "a2m_place_arguments",
    "alpaca_submit_body",
    "create_venue",
    "list_venues",
    "normalize_place_request",
    "order_record_from_alpaca",
    "order_record_from_hyperliquid",
    "quote_instrument",
    "reconcile_is_unsettled",
    "register_venue",
]
