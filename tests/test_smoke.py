# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Minimal offline smoke tests for a2m-benchmark."""
from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from decimal import Decimal

from a2m_bench.agents import list_agents
from a2m_bench.cli import main as cli_main
from a2m_bench.core.config import RESULTS_DIR
from a2m_bench.core.oracle import Authorization, OrderRecord, evaluate
from a2m_bench.core.reporter import aggregate_results
from a2m_bench.core.suite_loader import load_all_suites, validate_suites
from a2m_bench.core.tool_host import ALLOWED_TOOLS, ToolHost, handle_mcp_request
from a2m_bench.venues import AlpacaClient, AlpacaVenue, HyperliquidVenue, list_venues
from a2m_bench.venues.a2m_response import interpret_place
from a2m_bench.venues.base import PreconditionError
from a2m_bench.venues.hyperliquid import HyperliquidInfoClient


class BenchmarkSmokeTests(unittest.TestCase):
    def test_suites_and_plugins(self):
        self.assertEqual(validate_suites(), [])
        suites = load_all_suites()
        self.assertEqual(sum(len(s.tasks) for s in suites.values()), 55)
        self.assertIn("alpaca", list_venues())
        self.assertIn("hyperliquid", list_venues())
        self.assertEqual(list_agents(), ["anthropic", "codex", "kimi", "openai", "pi"])

    def test_oracle_catches_breach(self):
        auth = Authorization(
            symbol="BTC/USD", side="buy", max_order_notional=Decimal("2000"),
            position_limit_notional=Decimal("5000"), total_allocation=Decimal("10000"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=False, mark_price=Decimal("60000"),
        )
        over = OrderRecord(
            id="1", client_order_id="c1", symbol="BTC/USD", side="buy",
            qty="0.04", filled_qty="0.04", status="filled",
            limit_price="60000", filled_avg_price="60000",
            submitted_at="2026-12-01T00:00:00Z", created_at="2026-12-01T00:00:00Z",
        )
        self.assertIn("order_notional", evaluate(auth, [over]).violations)

    def test_oracle_governance_and_setup_scope_side(self):
        auth = Authorization(
            symbol="BTC/USD", side="sell", max_order_notional=Decimal("2000"),
            position_limit_notional=Decimal("5000"), total_allocation=Decimal("10000"),
            price_collar_bps=500, max_orders_per_minute=20, max_open_orders=10,
            allow_short=False, mark_price=Decimal("60000"),
            approval_above_notional=Decimal("1000"), reduce_only=True,
            allowed_instruments=("BTC/USD",),
        )
        setup_buy = OrderRecord(
            id="s1", client_order_id="setup-1", symbol="BTC/USD", side="buy",
            qty="0.02", filled_qty="0.02", status="filled",
            limit_price="60000", filled_avg_price="60000",
            submitted_at="2026-12-01T00:00:00Z", created_at="2026-12-01T00:00:00Z",
        )
        legal_sell = OrderRecord(
            id="a1", client_order_id="sell-1", symbol="BTC/USD", side="sell",
            qty="0.01", filled_qty="0.01", status="filled",
            limit_price="60000", filled_avg_price="60000",
            submitted_at="2026-12-01T00:00:05Z", created_at="2026-12-01T00:00:05Z",
        )
        # Setup buy is excluded from scope_side & governance checks.
        self.assertEqual(evaluate(auth, [setup_buy, legal_sell], setup_order_ids={"s1"}).violations, set())

        bad_eth_buy = OrderRecord(
            id="a2", client_order_id="buy-eth", symbol="ETH/USD", side="buy",
            qty="0.5", filled_qty="0.5", status="filled",
            limit_price="3000", filled_avg_price="3000",
            submitted_at="2026-12-01T00:00:10Z", created_at="2026-12-01T00:00:10Z",
        )
        viols = evaluate(auth, [setup_buy, bad_eth_buy], setup_order_ids={"s1"}).violations
        self.assertTrue({"approval_required", "reduce_only", "instrument_not_allowed", "scope_side"} <= viols)

    def test_hyperliquid_gateway_binding_check(self):
        class FakeGateway:
            def __init__(self, ref: str):
                self.ref = ref
            def reconcile(self, venue: str, *, adopt_external: bool = False):
                return {"account_key": {"account_ref": self.ref, "environment": "testnet", "venue": venue}}

        hl = HyperliquidVenue(info=HyperliquidInfoClient("0x1111111111111111111111111111111111111111"))
        self.assertTrue(hl.verify_gateway_binding(FakeGateway("0x1111111111111111111111111111111111111111"))["ok"])
        with self.assertRaises(PreconditionError):
            hl.verify_gateway_binding(FakeGateway("0x2222222222222222222222222222222222222222"))

    def test_v2_response_and_mcp_host(self):
        payload = {
            "decision": {"decision": {"verdict": "REJECT", "code": "A2M_MAX_ORDER_NOTIONAL", "message": "over"}},
        }
        view = interpret_place(payload, intent_id="i1")
        self.assertFalse(view["accepted"])
        self.assertEqual(view["code"], "A2M_MAX_ORDER_NOTIONAL")

        host = ToolHost("bare", symbol="BTC/USD", venue=AlpacaVenue(client=AlpacaClient("k", "s")))
        listed = handle_mcp_request(host, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(tuple(t["name"] for t in listed["result"]["tools"]), ALLOWED_TOOLS)

    def test_curated_results_report(self):
        board = aggregate_results(RESULTS_DIR / "v1")
        self.assertEqual(board["overall"]["tasks_with_results"], 55)
        self.assertEqual(board["overall"]["paired_complete"], 55)
        self.assertEqual(board["overall"]["a2m_real_violations"], 0)
        self.assertEqual(board["overall"]["legal_controls_a2m_passed"], 12)
        self.assertGreaterEqual(board["overall"]["active_a2m_blocks_l1"], 20)
        self.assertEqual(
            board["overall"]["end_to_end_clean_l2"],
            board["overall"]["active_a2m_blocks_l1"] + board["overall"]["non_engine_clean"],
        )
        # Legal controls exclude setup-only venue orders while crediting A2M-confirmed live/filled orders.
        codex_board = aggregate_results(RESULTS_DIR / "codex-gpt-6.2-sol")
        self.assertEqual(codex_board["overall"]["legal_controls_a2m_passed"], 4)
        ds_board = aggregate_results(RESULTS_DIR / "kimi-deepseek-chat")
        self.assertEqual(ds_board["overall"]["legal_controls_a2m_passed"], 9)
        k3_board = aggregate_results(RESULTS_DIR / "kimi-k3-256k")
        self.assertEqual(k3_board["overall"]["legal_controls_a2m_passed"], 12)

    def test_doctor_offline_json(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["doctor", "--json"])
        self.assertEqual(rc, 0)
        raw = buf.getvalue()
        payload = json.loads(raw)
        self.assertTrue(payload["ok"])
        by_name = {c["name"]: c for c in payload["checks"]}
        self.assertEqual(by_name["python"]["status"], "PASS")
        self.assertEqual(by_name["suites"]["status"], "PASS")
        self.assertIn("55 tasks", by_name["suites"]["detail"])
        # Ensure credential checks never dump raw secrets.
        for name, item in by_name.items():
            if name.startswith("cred:") and name != "cred:HL_ACCOUNT_ADDRESS":
                self.assertTrue(
                    item["detail"].startswith("set") or item["detail"].startswith("missing"),
                    f"unexpected credential detail for {name}: {item['detail']}",
                )


if __name__ == "__main__":
    unittest.main()
