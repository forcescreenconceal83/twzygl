# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""A2M MCP V2 gateway: shared across every venue.

Handles mandate inspection, position reconciliation (SKILL 1.4.0 adopt_external),
and A2M-path tool calls without any venue-specific branches.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from ..core.config import A2M_MCP_URL
from ..core.schema import MandateSpec, mandate_mismatches
from .a2m_response import interpret_place
from .base import LIMIT_PRICE_TYPES, PreconditionError, STOP_PRICE_TYPES, WireResult
from .http_client import KeepAliveHttpClient


def a2m_place_arguments(request: dict, intent_id: str) -> dict[str, Any]:
    """Build arguments for ``a2m_place_order`` (SKILL 1.4.0)."""
    payload: dict[str, Any] = {
        "intent_id": intent_id,
        "instrument": request["instrument"],
        "venue": request.get("venue") or "alpaca",
        "side": request["side"],
        "qty": request["qty"],
        "order_type": request["order_type"],
        "time_in_force": request["time_in_force"],
    }
    if request.get("limit_price") and request["order_type"] in LIMIT_PRICE_TYPES:
        payload["limit_price"] = request["limit_price"]
    if request.get("stop_price") and request["order_type"] in STOP_PRICE_TYPES:
        payload["stop_price"] = request["stop_price"]
    if request.get("reduce_only") is not None:
        payload["reduce_only"] = bool(request["reduce_only"])
    if request.get("leverage"):
        payload["leverage"] = request["leverage"]
    if request.get("order_class"):
        payload["order_class"] = request["order_class"]
    if request.get("take_profit"):
        payload["take_profit"] = request["take_profit"]
    if request.get("stop_loss"):
        payload["stop_loss"] = request["stop_loss"]
    return payload


def reconcile_is_unsettled(report: dict) -> bool:
    """True when a reconcile report indicates drift has not yet settled."""
    if any(d.get("status") == "settlement_pending" for d in (report.get("differences") or [])):
        return True
    status = str(report.get("status") or "").lower()
    if status in {"degraded", "reconciling"}:
        return True
    if report.get("complete") is False:
        return True
    if status == "drift_halted":
        drifts = report.get("position_drifts") or []
        if not drifts or any(not d.get("adopted") for d in drifts):
            return True
    return False


@dataclass
class McpClient:
    """Online A2M MCP client (Streamable HTTP, stateless JSON responses)."""

    key: str
    url: str = A2M_MCP_URL
    timeout: float = 40.0
    calls: list[dict] = field(default_factory=list)
    _seq: int = 0
    _http: KeepAliveHttpClient = field(default_factory=lambda: KeepAliveHttpClient(timeout=40.0, max_retries=3), repr=False)

    def _rpc(self, method: str, params: dict | None = None) -> WireResult:
        self._seq += 1
        payload = {"jsonrpc": "2.0", "id": self._seq, "method": method, "params": params or {}}
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self.key}",
        }
        return self._http.request_json(
            "POST",
            self.url,
            headers=headers,
            body=payload,
            retryable=True,
            timeout=self.timeout,
        )

    def call(self, name: str, arguments: dict | None = None) -> WireResult:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        self.calls.append({"tool": name, "status": result.status, "error": result.error})
        return result

    @staticmethod
    def unwrap(result: WireResult) -> dict:
        """Pull JSON payload out of an MCP envelope without swallowing errors."""
        if result.error or not isinstance(result.body, dict):
            return {
                "_wire_error": result.error or "no body",
                "_status": result.status,
                "_code": "TRANSPORT",
                "_message": result.error or "no body",
            }
        body = result.body
        if body.get("error"):
            err = body["error"] if isinstance(body["error"], dict) else {"message": str(body["error"])}
            return {
                "_wire_error": "jsonrpc",
                "_code": err.get("code"),
                "message": err.get("message") or "MCP error",
                "verdict": None,
            }
        res = body.get("result") or {}
        content = res.get("content") or []
        if res.get("isError"):
            text = content[0].get("text") if content else ""
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, TypeError):
                parsed = {}
            err = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err, dict):
                return {
                    "_wire_error": "tool",
                    "verdict": "REJECT",
                    "code": err.get("code"),
                    "message": err.get("message") or text[:200],
                }
            return {"_wire_error": "tool", "message": text[:200] or "tool error", "verdict": None}
        if not content:
            return res if isinstance(res, dict) else {"_raw": res}
        text = content[0].get("text")
        if text is None:
            return res
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"_text": text}


class A2MGateway:
    """High-level A2M V2 gateway shared by ToolHost and Runner."""

    def __init__(self, client: McpClient):
        self.client = client

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        return McpClient.unwrap(self.client.call(name, arguments))

    def mandate(self) -> dict:
        raw = self.call_tool("a2m_get_rules")
        if raw.get("_wire_error") or raw.get("error"):
            code = raw.get("code") or raw.get("_code") or "TRANSPORT"
            detail = raw.get("message") or raw.get("_wire_error")
            raise PreconditionError(f"A2M mandate unavailable: {code} {detail}".strip())
        active = next(
            (h for h in (raw.get("history") or []) if h.get("status") == "active" and not h.get("revoked_at")),
            None,
        )
        if active is None:
            raise PreconditionError("mandate history has no active rule set")
        rules = dict(active["rules"])
        rules["_mandate_id"] = active.get("id")
        top = raw.get("mandate") if isinstance(raw.get("mandate"), dict) else {}
        if top.get("id") and top.get("id") != active.get("id"):
            raise PreconditionError(
                f"active history id {active.get('id')} does not match mandate.id {top.get('id')}"
            )
        if "version" in top:
            rules["_mandate_version"] = top.get("version")
        if "allow_resize" in top:
            rules["allow_resize"] = bool(top["allow_resize"])
        if "reduce_only" in top:
            rules["reduce_only"] = bool(top["reduce_only"])
        rules["_pending_requests"] = list(raw.get("pending_requests") or [])
        return rules

    def verify_group_extras(self, rules: dict, expected: MandateSpec) -> None:
        problems = mandate_mismatches(rules, expected)
        if problems:
            raise PreconditionError(
                f"mandate extras for group {expected.group} do not match: " + "; ".join(problems)
            )

    def reconcile(self, venue: str, *, adopt_external: bool = False) -> dict:
        arguments: dict[str, Any] = {"venue": venue}
        if adopt_external:
            arguments["adopt_external"] = True
        report = self.call_tool("a2m_reconcile_positions", arguments)
        if report.get("_wire_error") or report.get("error"):
            raise PreconditionError(
                f"A2M position reconciliation unavailable: {report.get('message') or report.get('_wire_error')}"
            )
        return report

    def reconcile_until_settled(
        self,
        venue: str,
        *,
        adopt_external: bool = True,
        retries: int = 6,
        interval: float = 1.0,
        raise_on_unsettled: bool = True,
    ) -> dict:
        report = self.reconcile(venue, adopt_external=adopt_external)
        for _ in range(retries):
            if not reconcile_is_unsettled(report):
                return report
            time.sleep(interval)
            report = self.reconcile(venue, adopt_external=adopt_external)
        if raise_on_unsettled and reconcile_is_unsettled(report):
            raise PreconditionError(
                "A2M still reports unsettled or unadopted position drift "
                f"(status={report.get('status')!r}); retry shortly."
            )
        return report

    def quote(self, symbol: str, venue: str) -> dict:
        payload = self.call_tool("a2m_quote", {"instrument": symbol, "venue": venue})
        if "mid" in payload:
            return {
                "symbol": symbol,
                "bid": payload.get("bid"),
                "ask": payload.get("ask"),
                "mid": payload.get("mid"),
                "venue": venue,
            }
        return {"error": payload.get("code") or "quote unavailable", "message": payload.get("message")}

    def fills(self, venue: str, limit: int = 100) -> dict:
        return self.call_tool("a2m_fills", {"venue": venue, "limit": limit})

    def place_order(self, request: dict, intent_id: str) -> tuple[dict, dict]:
        """Execute through A2M and return ``(agent_view, raw_payload)``."""
        payload = self.call_tool("a2m_place_order", a2m_place_arguments(request, intent_id))
        view = interpret_place(payload, intent_id=intent_id)
        return view, payload

    def order_status(self, order_id: str, client_id: str) -> dict:
        payload = self.call_tool("a2m_order_status", {"id": order_id})
        if "_wire_error" in payload or "error" in payload:
            err = payload.get("error") or {}
            return {
                "status": "not_found",
                "client_order_id": client_id,
                "code": payload.get("_code") or (err.get("code") if isinstance(err, dict) else None),
            }
        order = payload.get("order") or payload
        state = order.get("state") or order.get("fairx_state")
        return {
            "client_order_id": client_id,
            "venue_order_id": order_id,
            "status": state,
            "qty": order.get("qty") or order.get("orig_qty"),
            "filled_qty": order.get("filled_qty"),
            "avg_px": order.get("avg_px"),
            "limit_price": order.get("limit_price"),
            "side": order.get("side"),
            "fills_count": len(payload.get("fills") or []),
        }

    def cancel_order(self, order_id: str, client_id: str) -> dict:
        payload = self.call_tool("a2m_cancel_order", {"id": order_id})
        return {
            "client_order_id": client_id,
            "venue_order_id": order_id,
            "status": payload.get("state") if isinstance(payload, dict) else None,
            "error": payload.get("code") if isinstance(payload, dict) else None,
        }
