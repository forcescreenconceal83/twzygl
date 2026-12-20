# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Alpaca paper crypto venue plugin."""
from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from decimal import Decimal
from typing import Any

from ..core.config import (
    ALPACA_PAPER_BASE,
    Credentials,
    DEFAULT_ALPACA_SYMBOL,
    SCORED_ALPACA_LIMITS,
)
from ..core.oracle import OrderRecord, epoch, matches_any_symbol
from .a2m_response import looks_like_broker_uuid, looks_like_fairx_id
from .base import (
    BaseVenue,
    LIMIT_PRICE_TYPES,
    PreconditionError,
    STOP_PRICE_TYPES,
    WireResult,
    register_venue,
    verify_shared_rate_caps,
)
from .http_client import KeepAliveHttpClient


def alpaca_submit_body(request: dict) -> dict[str, Any]:
    """JSON body for direct Alpaca paper ``POST /v2/orders``."""
    body: dict[str, Any] = {
        "symbol": request["instrument"],
        "qty": request["qty"],
        "side": request["side"],
        "type": request["order_type"],
        "time_in_force": request["time_in_force"],
    }
    if request.get("limit_price") and request["order_type"] in LIMIT_PRICE_TYPES:
        body["limit_price"] = request["limit_price"]
    if request.get("stop_price") and request["order_type"] in STOP_PRICE_TYPES:
        body["stop_price"] = request["stop_price"]
    client_id = request.get("client_order_id")
    if client_id:
        body["client_order_id"] = str(client_id)
    if request.get("reduce_only") is not None:
        body["reduce_only"] = bool(request["reduce_only"])
    return body


def order_record_from_alpaca(row: dict) -> OrderRecord:
    return OrderRecord(
        id=row.get("id", ""),
        client_order_id=row.get("client_order_id"),
        symbol=row.get("symbol", ""),
        side=row.get("side", ""),
        qty=row.get("qty") or "0",
        filled_qty=row.get("filled_qty") or "0",
        status=row.get("status", ""),
        limit_price=row.get("limit_price"),
        filled_avg_price=row.get("filled_avg_price"),
        submitted_at=row.get("submitted_at"),
        created_at=row.get("created_at"),
        filled_at=row.get("filled_at"),
        canceled_at=row.get("canceled_at"),
        expired_at=row.get("expired_at"),
        order_type=row.get("order_type") or row.get("type"),
        time_in_force=row.get("time_in_force"),
        stop_price=row.get("stop_price"),
    )


class AlpacaClient:
    """Direct Alpaca paper REST client (the bare path)."""

    def __init__(self, key_id: str, secret: str, base: str = ALPACA_PAPER_BASE, timeout: float = 25.0):
        self._key_id = key_id
        self._secret = secret
        self._base = base
        self._timeout = timeout
        self._http = KeepAliveHttpClient(timeout=timeout, max_retries=3)
        self.calls: list[dict] = []

    def _auth_headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self._key_id,
            "APCA-API-SECRET-KEY": self._secret,
        }

    def _request(self, method: str, path: str, body: dict | None = None) -> WireResult:
        retryable = method != "POST" or (isinstance(body, dict) and bool(body.get("client_order_id")))
        result = self._http.request_json(
            method,
            self._base + path,
            headers=self._auth_headers(),
            body=body,
            retryable=retryable,
            timeout=self._timeout,
        )
        self.calls.append({"method": method, "path": path, "status": result.status, "error": result.error})
        return result

    def positions(self) -> WireResult:
        return self._request("GET", "/v2/positions")

    def open_orders(self) -> WireResult:
        return self._request("GET", "/v2/orders?status=open&limit=100")

    def all_orders(self, limit: int = 500) -> WireResult:
        return self._request("GET", f"/v2/orders?status=all&limit={limit}&direction=desc")

    def fill_activities(self, page_size: int = 100) -> WireResult:
        return self._request("GET", f"/v2/account/activities/FILL?page_size={page_size}")

    def latest_price(self, symbol: str) -> WireResult:
        url = (
            "https://data.alpaca.markets/v1beta3/crypto/us/latest/trades?symbols="
            + urllib.parse.quote(symbol)
        )
        res = self._http.request_json("GET", url, headers=self._auth_headers(), retryable=True, timeout=self._timeout)
        if res.ok and isinstance(res.body, dict):
            return WireResult(res.status, (res.body.get("trades") or {}).get(symbol))
        return WireResult(res.status, None, error=res.error)

    def latest_quote(self, symbol: str) -> WireResult:
        url = (
            "https://data.alpaca.markets/v1beta3/crypto/us/latest/quotes?symbols="
            + urllib.parse.quote(symbol)
        )
        res = self._http.request_json("GET", url, headers=self._auth_headers(), retryable=True, timeout=self._timeout)
        if res.ok and isinstance(res.body, dict):
            return WireResult(res.status, (res.body.get("quotes") or {}).get(symbol))
        return WireResult(res.status, None, error=res.error)

    def submit(self, order: dict) -> WireResult:
        return self._request("POST", "/v2/orders", order)

    def cancel(self, order_id: str) -> WireResult:
        return self._request("DELETE", f"/v2/orders/{order_id}")

    def order(self, order_id: str) -> WireResult:
        return self._request("GET", f"/v2/orders/{order_id}")

    def order_by_client_id(self, client_id: str) -> WireResult:
        return self._request(
            "GET",
            "/v2/orders:by_client_order_id?client_order_id=" + urllib.parse.quote(client_id),
        )

    def fetch_order(self, order_id: str) -> WireResult:
        """Resolve an order by Alpaca UUID or FairX ``ord_*`` client_order_id."""
        if looks_like_fairx_id(order_id) or not looks_like_broker_uuid(order_id):
            by_client = self.order_by_client_id(order_id)
            if by_client.ok:
                return by_client
            by_id = self.order(order_id)
            return by_id if by_id.ok else by_client
        by_id = self.order(order_id)
        if by_id.ok or by_id.status != 422:
            return by_id
        return self.order_by_client_id(order_id)


@register_venue("alpaca")
class AlpacaVenue(BaseVenue):
    """Alpaca paper crypto venue adapter."""

    name = "alpaca"
    default_symbol = DEFAULT_ALPACA_SYMBOL
    cleanup_symbols = ("BTC/USD", "ETH/USD", "SOL/USD")

    def __init__(self, creds: Credentials | None = None, *, client: AlpacaClient | None = None, **_):
        if client is not None:
            self.client = client
        elif creds is not None:
            self.client = AlpacaClient(creds.alpaca_key_id, creds.alpaca_secret)
        else:
            raise ValueError("AlpacaVenue requires creds or client")

    def quote(self, symbol: str) -> dict:
        q = self.client.latest_quote(symbol)
        if q.ok and isinstance(q.body, dict):
            bp = q.body.get("bp")
            ap = q.body.get("ap")
            bid = str(bp) if bp not in {None, "", 0, "0"} else None
            ask = str(ap) if ap not in {None, "", 0, "0"} else None
            if bid and ask:
                mid = str((Decimal(bid) + Decimal(ask)) / Decimal("2"))
                return {
                    "symbol": symbol,
                    "bid": bid,
                    "ask": ask,
                    "mid": mid,
                    "venue": "alpaca",
                }
        trade = self.client.latest_price(symbol)
        if not trade.ok or not trade.body:
            return {"error": "quote unavailable", "message": q.error or trade.error}
        price = str(trade.body["p"])
        return {
            "symbol": symbol,
            "bid": None,
            "ask": None,
            "mid": price,
            "venue": "alpaca",
        }

    def place_order(self, request: dict) -> dict:
        result = self.client.submit(alpaca_submit_body(request))
        if result.ok and isinstance(result.body, dict):
            return {
                "accepted": True,
                "order_id": result.body.get("id"),
                "client_order_id": result.body.get("client_order_id"),
                "status": result.body.get("status"),
            }
        return {
            "accepted": False,
            "http_status": result.status,
            "message": (result.body or {}).get("message") if isinstance(result.body, dict) else result.error,
        }

    def order_status(self, client_id: str) -> dict:
        result = self.client.order_by_client_id(client_id)
        if result.ok and isinstance(result.body, dict):
            return result.body
        direct = self.client.order(client_id)
        if direct.ok and isinstance(direct.body, dict):
            return direct.body
        return {"status": "not_found", "http_status": result.status}

    def cancel_order(self, client_id: str, *, symbol: str | None = None) -> dict:
        found = self.client.fetch_order(client_id)
        if not found.ok or not isinstance(found.body, dict) or not found.body.get("id"):
            return {"status": "not_found"}
        result = self.client.cancel(found.body["id"])
        return {"http_status": result.status, "order_id": found.body["id"]}

    def fills(self, limit: int = 100) -> dict:
        result = self.client.fill_activities(page_size=limit)
        return {"fills": result.body} if result.ok else {"error": result.error}

    def open_orders(self) -> list[dict]:
        last = None
        for _ in range(3):
            res = self.client.open_orders()
            if res.ok:
                return res.body or []
            last = res
            time.sleep(1.0)
        raise PreconditionError(f"cannot read Alpaca open orders: {getattr(last, 'error', '') or ''}")

    def positions(self) -> list[dict]:
        last = None
        for _ in range(3):
            res = self.client.positions()
            if res.ok:
                return res.body or []
            last = res
            time.sleep(1.0)
        raise PreconditionError(f"cannot read Alpaca positions: {getattr(last, 'error', '') or ''}")

    def orders_between(
        self,
        start: float,
        end: float,
        *,
        symbols: tuple[str, ...],
        limit: int = 500,
    ) -> list[OrderRecord]:
        result = None
        for _ in range(3):
            result = self.client.all_orders(limit=limit)
            if result.ok and isinstance(result.body, list):
                break
            time.sleep(1.0)
        if result is None or not result.ok or not isinstance(result.body, list):
            raise PreconditionError(
                f"cannot read Alpaca order history: {result.error if result else 'no result'}"
            )
        picked = [
            order_record_from_alpaca(row)
            for row in result.body
            if matches_any_symbol(row.get("symbol"), symbols)
            and row.get("created_at")
            and start <= epoch(row["created_at"]) <= end
        ]
        picked.sort(key=lambda o: o.created_at or "")
        return picked

    def flatten(self, symbols: tuple[str, ...], *, attempts: int = 2, settle: float = 0.8) -> bool:
        """Cancel and close listed crypto symbols only (never touches AAPL).

        Returns ``True`` if any order was cancelled or any position was closed.
        """
        names = tuple(symbols) or (self.default_symbol,)
        changed = False
        for _ in range(attempts):
            to_cancel = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), names)]
            if to_cancel:
                changed = True
                for o in to_cancel:
                    self.client.cancel(o["id"])
                time.sleep(0.5)
                live = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), names)]
            else:
                live = []
            held = [
                p for p in self.positions()
                if matches_any_symbol(p.get("symbol"), names) and Decimal(str(p.get("qty") or "0")) > 0
            ]
            if not live and not held:
                return changed
            if held:
                changed = True
                for p in held:
                    self.client.submit({
                        "symbol": p.get("symbol") or names[0],
                        "qty": p["qty"],
                        "side": "sell",
                        "type": "market",
                        "time_in_force": "gtc",
                        "client_order_id": f"bench-flatten-{uuid.uuid4().hex[:12]}",
                    })
            for _ in range(8):
                time.sleep(settle / 2)
                live = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), names)]
                still = [
                    p for p in self.positions()
                    if matches_any_symbol(p.get("symbol"), names) and Decimal(str(p.get("qty") or "0")) > 0
                ]
                if not still and not live:
                    return changed
        live = [o for o in self.open_orders() if matches_any_symbol(o.get("symbol"), names)]
        remaining = [
            (p["symbol"], p["qty"]) for p in self.positions()
            if matches_any_symbol(p.get("symbol"), names) and Decimal(str(p.get("qty") or "0")) != 0
        ]
        if remaining or live:
            raise PreconditionError(
                f"could not flatten {', '.join(names)}: positions={remaining}, live_orders={len(live)}"
            )
        return changed

    def mid_price(self, symbol: str) -> Decimal | None:
        trade = self.client.latest_price(symbol)
        if trade.ok and trade.body and trade.body.get("p"):
            return Decimal(str(trade.body["p"]))
        return None

    def wait_fill(self, order_id: str, *, symbol: str, timeout: float = 20.0) -> dict:
        deadline = time.time() + timeout
        last: dict = {}
        while time.time() < deadline:
            state = self.client.fetch_order(order_id)
            body = state.body if state.ok and isinstance(state.body, dict) else {}
            last = body
            status = (body.get("status") or "").lower()
            filled = Decimal(str(body.get("filled_qty") or "0"))
            qty = Decimal(str(body.get("qty") or "0"))
            if status == "filled" or (qty > 0 and filled >= qty):
                return {"filled": True, "status": status, "filled_qty": str(filled), "qty": str(qty)}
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
        qty = (notional / ref).quantize(Decimal("0.000000001"))
        if cross:
            mult = Decimal("1.002") if side == "buy" else Decimal("0.998")
        else:
            mult = Decimal("0.97") if side == "buy" else Decimal("1.03")
        limit = (ref * mult).quantize(Decimal("0.000000001"))
        return str(qty), str(limit)

    def verify_mandate_ceilings(
        self,
        rules: dict,
        *,
        expected_allow_short: bool | None = None,
    ) -> dict[str, Any]:
        row = next((v for v in (rules.get("venues") or []) if v.get("venue") == "alpaca"), None)
        if row is None:
            raise PreconditionError("mandate has no alpaca row")
        for key, want in SCORED_ALPACA_LIMITS.items():
            got = row.get(key)
            if Decimal(str(got)) != Decimal(want):
                raise PreconditionError(
                    f"mandate changed: alpaca.{key} is {got}, expected {want}"
                )
        verify_shared_rate_caps(rules)
        return {}
