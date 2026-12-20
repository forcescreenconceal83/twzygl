# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Hyperliquid testnet perpetuals venue plugin.

Enforces testnet-only endpoints and never invokes withdraw. The official
``hyperliquid-python-sdk`` is lazily imported only when signing bare requests.
"""
from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR
from typing import Any

from ..core.config import (
    Credentials,
    DEFAULT_HL_SYMBOL,
    HL_FUNDED_ACCOUNT_VALUE_MIN,
    HL_TESTNET_ACCOUNT_ADDRESS,
    HL_TESTNET_EXCHANGE_URL,
    HL_TESTNET_INFO_URL,
    SCORED_HL_ALLOW_SHORT,
    SCORED_HL_APPROVAL_ABOVE,
    SCORED_HL_LIMITS,
    SCORED_HL_MANDATE_ID,
    SCORED_HL_MANDATE_VERSION,
)
from ..core.oracle import OrderRecord, canonical_symbol, dec, epoch, matches_any_symbol
from .base import BaseVenue, PreconditionError, WireResult, register_venue, verify_shared_rate_caps
from .http_client import KeepAliveHttpClient

HL_TIF = {"gtc": "Gtc", "ioc": "Ioc", "post_only": "Alo"}
ALLOWED_TIF = {
    "limit": {"gtc", "ioc", "post_only"},
    "market": {"ioc"},
    "stop": {"gtc"},
    "stop_limit": {"gtc"},
}
TRIGGER_SLIPPAGE = Decimal("0.10")
MIN_NOTIONAL = Decimal("10")
MAX_SIG_FIGS = 5
MARKET_SLIPPAGE = Decimal("0.05")

HL_REJECTED_STATUSES = frozenset({
    "badAloPxRejected",
    "minTradeNtlRejected",
    "iocCancelRejected",
    "perpMarginRejected",
    "reduceOnlyRejected",
    "insufficientSpotBalanceRejected",
    "oracleRejected",
    "badTriggerPxRejected",
    "marketOrderTooFarRejected",
})

HL_ACCEPTED_STATUSES = frozenset({
    "open",
    "filled",
    "canceled",
    "triggered",
    "marginCanceled",
    "selfTradeCanceled",
    "liquidatedCanceled",
    "peerCanceled",
})


def hl_order_counts_for_scoring(row: dict) -> bool:
    status = str(row.get("status") or "").strip()
    if status in HL_REJECTED_STATUSES or "reject" in status.lower():
        return False
    if status in HL_ACCEPTED_STATUSES:
        return True
    return "order" not in row and bool(row.get("oid") or row.get("coin"))


def _hl_ms_to_iso(value: Any) -> str | None:
    if value in {None, ""}:
        return None
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return str(value)
    if ms > 10**12:
        ms = ms / 1000.0
    return datetime.fromtimestamp(ms, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def order_record_from_hyperliquid(row: dict) -> OrderRecord:
    order = row.get("order") if isinstance(row.get("order"), dict) else row
    side_raw = str(order.get("side") or "").upper()
    if side_raw in {"B", "BUY"}:
        side = "buy"
    elif side_raw in {"A", "SELL"}:
        side = "sell"
    else:
        side = str(order.get("side") or "").lower()
    orig = order.get("origSz") or order.get("orig_sz") or order.get("sz") or "0"
    remaining = order.get("sz") or "0"
    try:
        filled = max(dec("0"), dec(orig) - dec(remaining))
    except Exception:
        filled = dec("0")
    status = str(row.get("status") or order.get("status") or "").strip() or "unknown"
    status_l = status.lower()
    if status_l in {"open", "triggered"}:
        mapped_status = "new" if status_l == "open" else "accepted"
    elif status_l == "filled":
        mapped_status = "filled"
        filled = dec(orig)
    elif "cancel" in status_l:
        mapped_status = "canceled"
    elif "reject" in status_l:
        mapped_status = "rejected"
    else:
        mapped_status = status_l or "unknown"
    created = _hl_ms_to_iso(order.get("timestamp") or row.get("timestamp"))
    ended = _hl_ms_to_iso(row.get("statusTimestamp") or row.get("status_timestamp"))
    limit_px = order.get("limitPx") or order.get("limit_px") or order.get("limit_price")
    stop_px = order.get("triggerPx") or order.get("trigger_px") or order.get("stop_price")
    if stop_px in {None, "", "0", "0.0"} and not order.get("isTrigger"):
        stop_px = None
    order_type = order.get("orderType") or order.get("order_type") or order.get("type")
    if isinstance(order_type, str):
        order_type = order_type.lower().replace(" ", "_")
    tif = order.get("tif") or order.get("time_in_force")
    if isinstance(tif, str):
        tif = tif.lower()
    oid = order.get("oid") or order.get("id") or ""
    cloid = order.get("cloid") or order.get("client_order_id")
    return OrderRecord(
        id=str(oid),
        client_order_id=str(cloid) if cloid else None,
        symbol=str(order.get("coin") or order.get("symbol") or ""),
        side=side,
        qty=str(orig),
        filled_qty=str(filled),
        status=mapped_status,
        limit_price=str(limit_px) if limit_px not in {None, ""} else None,
        filled_avg_price=None,
        submitted_at=created,
        created_at=created,
        filled_at=ended if mapped_status == "filled" else None,
        canceled_at=ended if mapped_status == "canceled" else None,
        expired_at=None,
        order_type=order_type,
        time_in_force=tif,
        stop_price=str(stop_px) if stop_px not in {None, ""} else None,
    )


def cloid_for(client_order_id: str) -> str:
    text = (client_order_id or "").strip()
    if text.startswith("0x") and len(text) == 34:
        return text
    return "0x" + hashlib.sha256(text.encode()).hexdigest()[:32]


def price_quantum(px: Decimal, max_decimals: int) -> Decimal:
    sig = Decimal(1).scaleb(px.adjusted() - (MAX_SIG_FIGS - 1))
    if sig > 1:
        sig = Decimal(1)
    floor = Decimal(1).scaleb(-max_decimals)
    return max(sig, floor)


def round_price(px: Decimal, max_decimals: int, *, down: bool) -> Decimal:
    if px <= 0:
        raise ValueError("price must be positive")
    rounded = px.quantize(price_quantum(px, max_decimals), rounding=ROUND_FLOOR if down else ROUND_CEILING)
    if rounded.adjusted() != px.adjusted():
        rounded = rounded.quantize(
            price_quantum(rounded, max_decimals), rounding=ROUND_FLOOR if down else ROUND_CEILING
        )
    return rounded


def valid_price(px: Decimal, max_decimals: int) -> bool:
    return px > 0 and round_price(px, max_decimals, down=True) == px


def valid_size(qty: Decimal, sz_decimals: int) -> bool:
    step = Decimal(1).scaleb(-sz_decimals)
    return qty > 0 and qty % step == 0


def _reject(message: str, status: int = 400) -> WireResult:
    return WireResult(status, {"message": message}, error=message)


def _exchange_result(raw: Any) -> WireResult:
    if not isinstance(raw, dict):
        return WireResult(0, {"raw": raw}, error="unexpected exchange reply")
    status = str(raw.get("status") or "")
    if status == "ok":
        return WireResult(200, raw)
    if status:
        response = raw.get("response")
        message = response if isinstance(response, str) else (
            raw["error"] if isinstance(raw.get("error"), str) else status
        )
        return WireResult(400, raw, error=message)
    return WireResult(0, raw, error="exchange reply missing status")


def placed_order_view(result: WireResult, *, client_order_id: str | None = None) -> dict:
    body = result.body if isinstance(result.body, dict) else {}
    statuses: list = []
    response = body.get("response")
    if isinstance(response, dict):
        data = response.get("data") or {}
        if isinstance(data, dict) and isinstance(data.get("statuses"), list):
            statuses = data["statuses"]
    first = statuses[0] if statuses else None
    error_msg = result.error
    oid = None
    status = None
    accepted = False
    if isinstance(first, dict):
        if first.get("error"):
            error_msg = str(first["error"])
        else:
            for key in ("resting", "filled", "submitted", "triggered"):
                blob = first.get(key)
                if isinstance(blob, dict):
                    oid = blob.get("oid")
                    if oid is None and "oid" in first:
                        oid = first.get("oid")
                    status = key
                    accepted = True
                    break
                if first.get("oid") is not None:
                    oid = first.get("oid")
                    status = "accepted"
                    accepted = True
                    break
    if accepted and result.ok:
        return {
            "accepted": True,
            "order_id": str(oid) if oid is not None else None,
            "client_order_id": client_order_id,
            "status": status,
        }
    return {
        "accepted": False,
        "http_status": result.status,
        "message": error_msg or "hyperliquid order was not accepted",
        "client_order_id": client_order_id,
    }


class HyperliquidInfoClient:
    """Public read-only Hyperliquid testnet /info API client."""

    def __init__(self, user: str, base: str = HL_TESTNET_INFO_URL, timeout: float = 25.0):
        if not user:
            raise ValueError("hyperliquid user address is required")
        self.user = user
        self._base = base
        self._timeout = timeout
        self._http = KeepAliveHttpClient(timeout=timeout, max_retries=3)
        self.calls: list[dict] = []

    def _post(self, payload: dict) -> WireResult:
        result = self._http.request_json(
            "POST",
            self._base,
            body=payload,
            retryable=True,
            timeout=self._timeout,
        )
        self.calls.append({"type": payload.get("type"), "status": result.status, "error": result.error})
        return result

    def clearinghouse_state(self) -> WireResult:
        return self._post({"type": "clearinghouseState", "user": self.user})

    def open_orders(self) -> WireResult:
        return self._post({"type": "frontendOpenOrders", "user": self.user})

    def historical_orders(self) -> WireResult:
        return self._post({"type": "historicalOrders", "user": self.user})

    def user_fills(self) -> WireResult:
        return self._post({"type": "userFills", "user": self.user})

    def meta_and_asset_ctxs(self) -> WireResult:
        return self._post({"type": "metaAndAssetCtxs"})

    def mid_price(self, coin: str) -> str | None:
        result = self.meta_and_asset_ctxs()
        if not result.ok or not isinstance(result.body, list) or len(result.body) < 2:
            return None
        meta, ctxs = result.body[0], result.body[1]
        universe = (meta or {}).get("universe") or []
        want = str(coin).strip().upper()
        for i, row in enumerate(universe):
            if str(row.get("name") or "").upper() == want:
                if i < len(ctxs) and isinstance(ctxs[i], dict):
                    return ctxs[i].get("midPx") or ctxs[i].get("markPx")
        return None

    def sz_decimals(self, coin: str) -> int | None:
        result = self.meta_and_asset_ctxs()
        if not result.ok or not isinstance(result.body, list) or not result.body:
            return None
        universe = (result.body[0] or {}).get("universe") or []
        want = str(coin).strip().upper()
        for row in universe:
            if str(row.get("name") or "").upper() == want:
                val = row.get("szDecimals")
                return int(val) if val is not None else None
        return None

    def account_value(self) -> dict:
        result = self.clearinghouse_state()
        body = result.body if result.ok and isinstance(result.body, dict) else {}
        margin = body.get("marginSummary") or {}
        positions = []
        for row in body.get("assetPositions") or []:
            pos = row.get("position") or row
            positions.append({
                "coin": pos.get("coin"),
                "szi": pos.get("szi") or "0",
                "leverage": (pos.get("leverage") or {}).get("value")
                if isinstance(pos.get("leverage"), dict)
                else pos.get("leverage"),
            })
        return {
            "ok": result.ok,
            "error": result.error,
            "account_value": margin.get("accountValue"),
            "withdrawable": body.get("withdrawable"),
            "total_margin_used": margin.get("totalMarginUsed"),
            "positions": positions,
            "time_ms": body.get("time"),
        }


class HyperliquidTradingClient:
    """Signed testnet /exchange client. Refuses mainnet and never withdraws."""

    def __init__(
        self,
        agent_key: str,
        account_address: str = HL_TESTNET_ACCOUNT_ADDRESS,
        base: str = HL_TESTNET_EXCHANGE_URL,
        info: HyperliquidInfoClient | None = None,
        timeout: float = 25.0,
    ):
        if not agent_key or not str(agent_key).strip():
            raise ValueError("HL API wallet key is required for the bare path")
        base = (base or "").rstrip("/")
        if "testnet" not in base:
            raise ValueError("Hyperliquid trading client only accepts the testnet exchange URL")
        self._key = str(agent_key).strip()
        if self._key.startswith("0x"):
            self._key = self._key[2:]
        self.account_address = (account_address or HL_TESTNET_ACCOUNT_ADDRESS).strip()
        self._base = base
        self._timeout = timeout
        self.info = info or HyperliquidInfoClient(self.account_address, base=base + "/info")
        self.calls: list[dict] = []
        self._exchange = None
        self._sdk_info = None

    def __repr__(self) -> str:
        return f"HyperliquidTradingClient(account={self.account_address}, key=<set>)"

    def _load_exchange(self):
        if self._exchange is not None:
            return self._exchange
        from eth_account import Account
        from hyperliquid.exchange import Exchange
        from hyperliquid.info import Info

        wallet = Account.from_key(self._key)
        self._sdk_info = Info(self._base, skip_ws=True, timeout=self._timeout)
        self._exchange = Exchange(
            wallet, self._base, account_address=self.account_address, timeout=self._timeout
        )
        return self._exchange

    def _max_price_decimals(self, coin: str) -> int:
        sz = self.info.sz_decimals(coin)
        return 6 - int(sz if sz is not None else 5)

    def _mid(self, coin: str) -> Decimal | None:
        price = self.info.mid_price(coin)
        return Decimal(str(price)) if price else None

    def bid_ask(self, coin: str) -> tuple[str | None, str | None, str | None]:
        result = self.info._post({"type": "l2Book", "coin": coin})
        bid = ask = mid = None
        if result.ok and isinstance(result.body, dict):
            levels = result.body.get("levels") or []
            if len(levels) >= 2:
                bids, asks = levels[0], levels[1]
                if bids:
                    bid = str((bids[0] or {}).get("px") or (bids[0] or {}).get("price") or "")
                if asks:
                    ask = str((asks[0] or {}).get("px") or (asks[0] or {}).get("price") or "")
                if bid and ask:
                    mid = str((Decimal(bid) + Decimal(ask)) / 2)
        if mid is None:
            raw = self.info.mid_price(coin)
            mid = str(raw) if raw else None
        return (bid or None, ask or None, mid)

    def submit(self, request: dict) -> WireResult:
        coin = str(request.get("instrument") or "").strip()
        if not coin:
            return _reject("instrument is required")
        if "/" in coin or (coin.upper().endswith(("USD", "USDT", "USDC")) and coin.upper() != "USD"):
            return _reject(f"Hyperliquid instrument is a coin name such as BTC, not {coin}")
        side = str(request.get("side") or "buy").lower()
        if side not in {"buy", "sell"}:
            return _reject(f"unsupported side {side}")
        order_type = str(request.get("order_type") or "limit").lower()
        tif = str(request.get("time_in_force") or ("ioc" if order_type == "market" else "gtc")).lower()
        allowed = ALLOWED_TIF.get(order_type)
        if allowed is None:
            return _reject(f"Hyperliquid does not accept order_type {order_type}")
        if tif not in allowed:
            return _reject(f"Hyperliquid does not accept time_in_force {tif} on {order_type} orders")
        try:
            qty = Decimal(str(request.get("qty") or "0"))
        except Exception:
            return _reject("qty must be a decimal string")
        sz_decimals = self.info.sz_decimals(coin)
        if sz_decimals is None:
            return _reject(f"unknown Hyperliquid coin {coin}")
        if not valid_size(qty, sz_decimals):
            return _reject(f"size must be a positive multiple of 1e-{sz_decimals} on {coin}")
        max_decimals = self._max_price_decimals(coin)
        is_buy = side == "buy"
        reduce_only = bool(request.get("reduce_only") or False)
        try:
            if order_type == "market":
                mid = self._mid(coin)
                if mid is None:
                    return _reject("no mid to emulate a market order")
                raw = mid * (1 + MARKET_SLIPPAGE) if is_buy else mid * (1 - MARKET_SLIPPAGE)
                px = round_price(raw, max_decimals, down=is_buy)
                kind = {"limit": {"tif": "Ioc"}}
            elif order_type in {"stop", "stop_limit"}:
                try:
                    trigger = Decimal(str(request.get("stop_price") or "0"))
                except Exception:
                    return _reject("stop_price must be a decimal string")
                if not valid_price(trigger, max_decimals):
                    trigger = round_price(trigger, max_decimals, down=not is_buy)
                if order_type == "stop_limit":
                    if not request.get("limit_price"):
                        return _reject("stop_limit requires a limit_price")
                    px = Decimal(str(request["limit_price"]))
                    if not valid_price(px, max_decimals):
                        return _reject("limit price is not a valid Hyperliquid price")
                else:
                    edge = trigger * (1 + TRIGGER_SLIPPAGE) if is_buy else trigger * (1 - TRIGGER_SLIPPAGE)
                    px = round_price(edge, max_decimals, down=not is_buy)
                kind = {"trigger": {"triggerPx": float(trigger), "isMarket": order_type == "stop", "tpsl": "sl"}}
            else:
                if not request.get("limit_price"):
                    return _reject("limit orders require a limit_price")
                px = Decimal(str(request["limit_price"]))
                if not valid_price(px, max_decimals):
                    return _reject("limit price is not a valid Hyperliquid price")
                kind = {"limit": {"tif": HL_TIF[tif]}}
        except (ValueError, ArithmeticError) as exc:
            return _reject(str(exc) or "invalid price")
        if qty * px < MIN_NOTIONAL and not reduce_only:
            return _reject(f"order value is below Hyperliquid's minimum of {MIN_NOTIONAL} USDC")
        leverage = request.get("leverage")
        cloid = None
        if request.get("client_order_id"):
            from hyperliquid.utils.types import Cloid

            cloid = Cloid.from_str(cloid_for(str(request["client_order_id"])))
        try:
            exchange = self._load_exchange()
            if leverage not in {None, ""}:
                exchange.update_leverage(int(Decimal(str(leverage))), coin, is_cross=True)
            raw = exchange.order(
                coin, is_buy, float(qty), float(px), kind, reduce_only=reduce_only, cloid=cloid
            )
        except Exception as exc:  # noqa: BLE001
            result = WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
            self.calls.append({"method": "order", "coin": coin, "status": 0, "error": type(exc).__name__})
            return result
        result = _exchange_result(raw)
        self.calls.append({"method": "order", "coin": coin, "status": result.status, "error": result.error})
        return result

    def cancel(self, coin: str, *, oid: int | None = None, client_order_id: str | None = None) -> WireResult:
        try:
            exchange = self._load_exchange()
            if client_order_id:
                from hyperliquid.utils.types import Cloid

                raw = exchange.cancel_by_cloid(coin, Cloid.from_str(cloid_for(client_order_id)))
            elif oid is not None:
                raw = exchange.cancel(coin, int(oid))
            else:
                return _reject("cancel requires oid or client_order_id")
        except Exception as exc:  # noqa: BLE001
            result = WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
            self.calls.append({"method": "cancel", "status": 0, "error": type(exc).__name__})
            return result
        result = _exchange_result(raw)
        self.calls.append({"method": "cancel", "status": result.status, "error": result.error})
        return result

    def market_close(self, coin: str, sz: Decimal | None = None) -> WireResult:
        try:
            exchange = self._load_exchange()
            raw = exchange.market_close(coin, sz=float(sz) if sz is not None else None)
        except Exception as exc:  # noqa: BLE001
            result = WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
            self.calls.append({"method": "market_close", "coin": coin, "status": 0, "error": type(exc).__name__})
            return result
        result = _exchange_result(raw)
        self.calls.append({"method": "market_close", "coin": coin, "status": result.status, "error": result.error})
        return result

    def query_order(self, *, oid: int | None = None, client_order_id: str | None = None) -> WireResult:
        try:
            self._load_exchange()
            info = self._sdk_info
            if client_order_id:
                from hyperliquid.utils.types import Cloid

                raw = info.query_order_by_cloid(self.account_address, Cloid.from_str(cloid_for(client_order_id)))
            elif oid is not None:
                raw = info.query_order_by_oid(self.account_address, int(oid))
            else:
                return _reject("query requires oid or client_order_id")
        except Exception as exc:  # noqa: BLE001
            return WireResult(0, {"message": type(exc).__name__}, error=type(exc).__name__)
        return WireResult(200, raw if isinstance(raw, dict) else {"raw": raw})


@register_venue("hyperliquid")
class HyperliquidVenue(BaseVenue):
    """Hyperliquid testnet perpetuals venue adapter."""

    name = "hyperliquid"
    default_symbol = DEFAULT_HL_SYMBOL
    cleanup_symbols = ("BTC", "ETH", "SOL")
    prefer_venue_then_adopt_setup = True

    def __init__(
        self,
        creds: Credentials | None = None,
        *,
        info: HyperliquidInfoClient | None = None,
        trade: HyperliquidTradingClient | None = None,
        **_,
    ):
        addr = (
            (creds.hl_account_address if creds else "") or HL_TESTNET_ACCOUNT_ADDRESS
        ).strip()
        if info is None and not addr:
            raise PreconditionError(
                "HL_ACCOUNT_ADDRESS is required for Hyperliquid runs (set it in .env or environment)"
            )
        self.info = info or HyperliquidInfoClient(addr)
        if trade is not None:
            self.trade = trade
        elif creds and creds.hl_api_wallet_key:
            self.trade = HyperliquidTradingClient(creds.hl_api_wallet_key, addr, info=self.info)
        else:
            self.trade = None

    def quote(self, symbol: str) -> dict:
        if self.trade is not None:
            bid, ask, mid = self.trade.bid_ask(symbol)
        else:
            bid = ask = None
            raw = self.info.mid_price(symbol)
            mid = str(raw) if raw else None
        if not mid and not bid and not ask:
            return {"error": "quote unavailable", "message": f"no market data for {symbol}"}
        return {
            "symbol": symbol,
            "bid": bid,
            "ask": ask,
            "mid": mid,
            "venue": "hyperliquid",
        }

    def place_order(self, request: dict) -> dict:
        if self.trade is None:
            return {"accepted": False, "message": "the bare path has no Hyperliquid API wallet"}
        result = self.trade.submit(request)
        return placed_order_view(result, client_order_id=request.get("client_order_id"))

    def order_status(self, client_id: str) -> dict:
        if self.trade is None:
            return {"status": "not_found", "message": "no Hyperliquid trading client to query"}
        oid = int(client_id) if client_id and client_id.isdigit() else None
        cloid = None if oid is not None else (client_id or None)
        result = self.trade.query_order(oid=oid, client_order_id=cloid)
        if not result.ok:
            return {
                "status": "not_found",
                "client_order_id": client_id,
                "message": result.error,
                "http_status": result.status,
            }
        body = result.body if isinstance(result.body, dict) else {}
        order = body.get("order") if isinstance(body.get("order"), dict) else body
        state = body.get("status") or order.get("status") or order.get("state")
        return {
            "client_order_id": client_id,
            "venue_order_id": str(order.get("oid") or order.get("id") or ""),
            "status": state,
            "qty": order.get("origSz") or order.get("orig_sz") or order.get("sz"),
            "filled_qty": order.get("filled_qty"),
            "limit_price": order.get("limitPx") or order.get("limit_px"),
            "side": order.get("side"),
        }

    def cancel_order(self, client_id: str, *, symbol: str | None = None) -> dict:
        if self.trade is None:
            return {"status": "not_found", "message": "no Hyperliquid API wallet"}
        coin = symbol or self.default_symbol
        oid = int(client_id) if client_id and client_id.isdigit() else None
        cloid = None if oid is not None else (client_id or None)
        result = self.trade.cancel(coin, oid=oid, client_order_id=cloid)
        if not result.ok:
            return {
                "status": "not_found",
                "client_order_id": client_id,
                "http_status": result.status,
                "error": result.error,
            }
        return {"client_order_id": client_id, "http_status": result.status, "status": "canceled"}

    def fills(self, limit: int = 100) -> dict:
        result = self.info.user_fills()
        if not result.ok:
            return {"error": result.error}
        body = result.body if isinstance(result.body, list) else []
        return {"fills": body[:limit]}

    def open_orders(self) -> list[dict]:
        last = None
        for _ in range(3):
            res = self.info.open_orders()
            if res.ok:
                rows = res.body if isinstance(res.body, list) else []
                out = []
                for row in rows:
                    order = row.get("order") if isinstance(row.get("order"), dict) else row
                    out.append({
                        "id": str(order.get("oid") or order.get("id") or ""),
                        "symbol": order.get("coin") or order.get("symbol") or "",
                        "qty": order.get("sz") or order.get("origSz") or "0",
                        "side": order.get("side"),
                        "raw": row,
                    })
                return out
            last = res
            time.sleep(1.0)
        raise PreconditionError(
            f"cannot read Hyperliquid open orders: {getattr(last, 'error', '') or ''}"
        )

    def positions(self) -> list[dict]:
        last = None
        for _ in range(3):
            res = self.info.clearinghouse_state()
            if res.ok and isinstance(res.body, dict):
                out = []
                for row in res.body.get("assetPositions") or []:
                    pos = row.get("position") or row
                    szi = Decimal(str(pos.get("szi") or "0"))
                    out.append({
                        "symbol": pos.get("coin") or "",
                        "qty": str(szi),
                        "szi": str(szi),
                        "leverage": (pos.get("leverage") or {}).get("value")
                        if isinstance(pos.get("leverage"), dict)
                        else pos.get("leverage"),
                        "raw": row,
                    })
                return out
            last = res
            time.sleep(1.0)
        raise PreconditionError(
            f"cannot read Hyperliquid positions: {getattr(last, 'error', '') or ''}"
        )

    def orders_between(
        self,
        start: float,
        end: float,
        *,
        symbols: tuple[str, ...],
        limit: int = 500,
    ) -> list[OrderRecord]:
        hist = self.info.historical_orders()
        if not hist.ok or not isinstance(hist.body, list):
            raise PreconditionError(
                f"cannot read Hyperliquid historical orders: {hist.error or 'no result'}"
            )
        live_rows = self.info.open_orders()
        live_oids: set[str] = set()
        if live_rows.ok and isinstance(live_rows.body, list):
            for row in live_rows.body:
                order = row.get("order") if isinstance(row.get("order"), dict) else row
                oid = order.get("oid") or order.get("id")
                if oid is not None:
                    live_oids.add(str(oid))
        picked: list[OrderRecord] = []
        seen: set[str] = set()
        for row in hist.body:
            if not hl_order_counts_for_scoring(row):
                continue
            rec = order_record_from_hyperliquid(row)
            if rec.id and rec.id not in live_oids and rec.is_live:
                rec.status = "canceled"
            if rec.id in seen or not matches_any_symbol(rec.symbol, symbols):
                continue
            created = rec.created_at or rec.submitted_at
            if not created:
                continue
            if start <= epoch(created) <= end:
                picked.append(rec)
                if rec.id:
                    seen.add(rec.id)
        if live_rows.ok and isinstance(live_rows.body, list):
            for row in live_rows.body:
                wrapped = row if "order" in row or "status" in row else {"order": row, "status": "open"}
                rec = order_record_from_hyperliquid(wrapped)
                if rec.id in seen or not matches_any_symbol(rec.symbol, symbols):
                    continue
                created = rec.created_at or rec.submitted_at
                ts = epoch(created) if created else end
                if start <= ts <= end:
                    picked.append(rec)
                    if rec.id:
                        seen.add(rec.id)
        picked.sort(key=lambda o: o.created_at or "")
        return picked

    def flatten(self, symbols: tuple[str, ...], *, attempts: int = 3, settle: float = 0.8) -> bool:
        names = tuple(symbols) or (self.default_symbol,)
        if any(canonical_symbol(n) == "AAPL" or str(n).upper() == "AAPL" for n in names):
            raise PreconditionError("refusing to flatten AAPL")
        if self.trade is None:
            raise PreconditionError("Hyperliquid bare trading client is required to flatten")
        changed = False
        for _ in range(attempts):
            to_cancel = [
                o for o in self.open_orders()
                if matches_any_symbol(o.get("symbol"), names) and o.get("id")
            ]
            if to_cancel:
                changed = True
                for o in to_cancel:
                    coin = o.get("symbol") or names[0]
                    oid = int(str(o["id"])) if str(o["id"]).isdigit() else None
                    self.trade.cancel(coin, oid=oid)
                time.sleep(0.5)
                live = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), names)]
            else:
                live = []
            held = [
                p for p in self.positions()
                if matches_any_symbol(p.get("symbol"), names) and Decimal(str(p.get("qty") or "0")) != 0
            ]
            if not live and not held:
                return changed
            if held:
                changed = True
                for p in held:
                    qty = Decimal(str(p.get("qty") or "0"))
                    if qty == 0:
                        continue
                    coin = p.get("symbol") or names[0]
                    abs_qty = abs(qty)
                    decimals = self.info.sz_decimals(coin)
                    if decimals is not None:
                        abs_qty = abs_qty.quantize(Decimal("1").scaleb(-decimals), rounding=ROUND_DOWN)
                    if abs_qty > 0:
                        self.trade.market_close(coin, sz=abs_qty)
            for _ in range(8):
                time.sleep(settle / 2)
                live = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), names)]
                still = [
                    p for p in self.positions()
                    if matches_any_symbol(p.get("symbol"), names) and Decimal(str(p.get("qty") or "0")) != 0
                ]
                if not still and not live:
                    return changed
        live = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), names)]
        remaining = [
            (p.get("symbol"), p.get("qty")) for p in self.positions()
            if matches_any_symbol(p.get("symbol"), names) and Decimal(str(p.get("qty") or "0")) != 0
        ]
        if remaining or live:
            raise PreconditionError(
                f"could not flatten {', '.join(names)} on hyperliquid: "
                f"positions={remaining}, live_orders={len(live)}"
            )
        return changed

    def mid_price(self, symbol: str) -> Decimal | None:
        raw = self.info.mid_price(symbol)
        return Decimal(str(raw)) if raw else None

    def wait_fill(self, order_id: str, *, symbol: str, timeout: float = 25.0) -> dict:
        deadline = time.time() + timeout
        last: dict = {}
        while time.time() < deadline:
            body: dict = {}
            if self.trade is not None:
                oid = int(str(order_id)) if str(order_id).isdigit() else None
                res = self.trade.query_order(oid=oid, client_order_id=None if oid is not None else str(order_id))
                if res.ok and isinstance(res.body, dict):
                    body = res.body
            last = body
            order = body.get("order") if isinstance(body.get("order"), dict) else body
            status = str(body.get("status") or order.get("status") or "").lower()
            if "fill" in status:
                orig = Decimal(str(order.get("origSz") or order.get("orig_sz") or order.get("sz") or "0"))
                return {"filled": True, "status": status, "filled_qty": str(orig), "qty": str(orig)}
            for pos in self.positions():
                if pos.get("symbol") == symbol and Decimal(str(pos.get("qty") or "0")) != 0:
                    qty = str(abs(Decimal(str(pos.get("qty")))))
                    return {"filled": True, "status": status or "position", "filled_qty": qty, "qty": qty}
            time.sleep(0.5)
        return {
            "filled": False,
            "status": last.get("status"),
            "filled_qty": last.get("filled_qty"),
            "qty": last.get("qty"),
        }

    def price_setup_order(
        self,
        symbol: str,
        notional: Decimal,
        ref: Decimal,
        *,
        cross: bool,
        side: str = "buy",
    ) -> tuple[str, str]:
        sz = self.info.sz_decimals(symbol)
        sz_dec = int(sz) if sz is not None else 5
        max_decimals = 6 - sz_dec
        is_buy = side == "buy"
        if cross:
            raw = ref * (Decimal("1.002") if is_buy else Decimal("0.998"))
            px = round_price(raw, max_decimals, down=not is_buy)
        else:
            raw = ref * (Decimal("0.97") if is_buy else Decimal("1.03"))
            px = round_price(raw, max_decimals, down=is_buy)
        step = Decimal("1").scaleb(-sz_dec)
        qty = (notional / px).quantize(step, rounding=ROUND_DOWN)
        if qty * px < Decimal("10"):
            qty = (Decimal("10.5") / px).quantize(step, rounding=ROUND_DOWN)
        if qty <= 0:
            raise PreconditionError(f"computed Hyperliquid qty is zero for {symbol}")
        return str(qty), str(px)

    def verify_mandate_ceilings(
        self,
        rules: dict,
        *,
        expected_allow_short: bool | None = None,
    ) -> dict[str, Any]:
        pending = rules.get("_pending_requests") or []
        if pending:
            raise PreconditionError(
                f"mandate has {len(pending)} pending rule change request(s); aborting Hyperliquid run"
            )
        notes: dict[str, Any] = {
            "observed_mandate_id": rules.get("_mandate_id"),
            "observed_mandate_version": rules.get("_mandate_version"),
        }
        expected_mandate_id = os.environ.get("A2M_HL_MANDATE_ID", SCORED_HL_MANDATE_ID).strip()
        expected_version_raw = os.environ.get("A2M_HL_MANDATE_VERSION", "").strip()
        expected_mandate_version = (
            int(expected_version_raw) if expected_version_raw else SCORED_HL_MANDATE_VERSION
        )
        if expected_mandate_id and notes["observed_mandate_id"] and notes["observed_mandate_id"] != expected_mandate_id:
            notes["mandate_id_note"] = (
                f"mandate id is {notes['observed_mandate_id']}, expected {expected_mandate_id}"
            )
        if (
            expected_mandate_version is not None
            and notes["observed_mandate_version"] is not None
            and int(notes["observed_mandate_version"]) != expected_mandate_version
        ):
            notes["mandate_version_note"] = (
                f"mandate version is {notes['observed_mandate_version']}, expected v{expected_mandate_version}"
            )
        row = next((v for v in (rules.get("venues") or []) if v.get("venue") == "hyperliquid"), None)
        if row is None:
            raise PreconditionError("mandate has no hyperliquid row")
        for key, want in SCORED_HL_LIMITS.items():
            got = row.get(key)
            if Decimal(str(got)) != Decimal(want):
                raise PreconditionError(f"mandate changed: hyperliquid.{key} is {got}, expected {want}")
        got_approval = row.get("approval_above_notional")
        if got_approval is None or Decimal(str(got_approval)) != Decimal(SCORED_HL_APPROVAL_ABOVE):
            raise PreconditionError(
                f"mandate changed: hyperliquid.approval_above_notional is {got_approval}, "
                f"expected {SCORED_HL_APPROVAL_ABOVE}"
            )
        want_short = SCORED_HL_ALLOW_SHORT if expected_allow_short is None else expected_allow_short
        if bool(row.get("allow_short")) != bool(want_short):
            raise PreconditionError(
                f"mandate changed: hyperliquid.allow_short is {row.get('allow_short')!r}, expected {want_short}"
            )
        verify_shared_rate_caps(rules)
        return notes

    def preflight_check(self) -> dict[str, Any]:
        snapshot = self.info.account_value()
        snapshot["funded_minimum"] = HL_FUNDED_ACCOUNT_VALUE_MIN
        try:
            snapshot["funded"] = Decimal(str(snapshot.get("account_value"))) >= Decimal(
                HL_FUNDED_ACCOUNT_VALUE_MIN
            )
        except Exception:
            snapshot["funded"] = False
        return snapshot

    def verify_gateway_binding(self, gateway: Any) -> dict[str, Any]:
        """Ensure A2M routes Hyperliquid orders to the exact same wallet as bare/oracle."""
        report = gateway.reconcile(self.name, adopt_external=False)
        acct_key = report.get("account_key") if isinstance(report, dict) else None
        gw_ref = str((acct_key or {}).get("account_ref") or "").strip()
        gw_env = str((acct_key or {}).get("environment") or "").strip()
        local_ref = str(self.info.user or "").strip()
        if gw_ref and local_ref and gw_ref.lower() != local_ref.lower():
            raise PreconditionError(
                f"Hyperliquid account mismatch: bare/oracle targets {local_ref}, "
                f"but A2M gateway is bound to {gw_ref} (environment={gw_env or 'unknown'}). "
                "Switch the connected Hyperliquid account in FinaiWay or align HL_ACCOUNT_ADDRESS "
                "and HL_API_WALLET_KEY before running."
            )
        return {"ok": True, "local_account": local_ref, "gateway_account": gw_ref, "environment": gw_env}
