"""
Test suite for dashboard API and MT5 service.
"""

import os
import sys
import unittest
from collections import namedtuple
from unittest.mock import patch
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dashboard.mt5_service import (
    get_total_profit,
    get_overview_metrics,
    get_symbol_wise_records,
    get_symbol_wise_performance,
    get_pair_calendar_data,
    get_trades_info,
    ensure_mt5_connected
)
from dashboard.server import parse_datetime_param, DashboardAPIHandler


FakeDeal = namedtuple(
    "FakeDeal",
    ["ticket", "order", "time", "type", "entry", "magic", "position_id",
     "volume", "price", "commission", "swap", "profit", "symbol", "comment"]
)


class TestDashboardAPI(unittest.TestCase):
    def test_date_parser(self):
        dt1 = parse_datetime_param("2026-01-01", is_end=False)
        self.assertEqual(dt1, datetime(2026, 1, 1, 0, 0, 0))

        dt2 = parse_datetime_param("2026-11-23", is_end=True)
        self.assertEqual(dt2, datetime(2026, 11, 23, 23, 59, 59))

    def test_total_profit_function_signature(self):
        res = get_total_profit(datetime(2026, 1, 1), datetime(2026, 1, 31))
        self.assertIsInstance(res, float)

    def test_overview_metrics_signature(self):
        res = get_overview_metrics(datetime(2026, 1, 1), datetime(2026, 11, 23))
        self.assertIn("status", res)
        self.assertIn("net_profit", res)
        self.assertIn("win_rate", res)
        self.assertIn("profit_factor", res)
        self.assertIn("total_trades", res)

    def test_symbol_wise_records(self):
        records = get_symbol_wise_records(datetime(2026, 1, 1), datetime(2026, 11, 23), force_sample=True)
        self.assertIsInstance(records, list)
        self.assertTrue(len(records) > 0)
        first = records[0]
        self.assertIn("pair", first)
        self.assertIn("trades", first)
        self.assertIn("win_rate", first)
        self.assertIn("net_pnl", first)

    def test_static_files_exist(self):
        html_file = os.path.join(BASE_DIR, "index.html")
        css_file = os.path.join(BASE_DIR, "static", "css", "style.css")
        js_file = os.path.join(BASE_DIR, "static", "js", "app.js")
        self.assertTrue(os.path.exists(html_file))
        self.assertTrue(os.path.exists(css_file))
        self.assertTrue(os.path.exists(js_file))

    def test_pair_calendar_data(self):
        cal = get_pair_calendar_data("BTCUSDz", year=2026, month=11)
        self.assertEqual(cal["status"], "success")
        self.assertIn("symbol", cal)
        self.assertIn("month_net_pnl", cal)
        self.assertIn("winning_days", cal)
        self.assertIn("losing_days", cal)
        self.assertIn("win_rate", cal)
        self.assertIn("profit_factor", cal)
        self.assertIn("days", cal)
        self.assertIn("total_days_in_month", cal)

    def test_get_trades_info_closed_in_period(self):
        t_prev_open = int(datetime(2026, 11, 30, 22, 0, 0).timestamp())
        t_day_close = int(datetime(2026, 12, 1, 9, 15, 0).timestamp())
        t_still_open = int(datetime(2026, 12, 1, 10, 0, 0).timestamp())
        t_after_close = int(datetime(2026, 12, 2, 1, 0, 0).timestamp())

        range_deals = [
            FakeDeal(2, 2, t_day_close, 1, 1, 100, 500, 0.01, 95500.0, -0.10, 0.0, 5.00, "BTCUSDz", "tp"),
            FakeDeal(3, 3, t_still_open, 0, 0, 100, 501, 0.01, 95600.0, -0.10, 0.0, 0.00, "BTCUSDz", "open"),
            FakeDeal(4, 4, t_after_close, 1, 1, 100, 502, 0.01, 95700.0, -0.10, 0.0, 2.00, "BTCUSDz", "next day"),
        ]
        pos_500 = [
            FakeDeal(1, 1, t_prev_open, 0, 0, 100, 500, 0.01, 95000.0, -0.10, 0.0, 0.00, "BTCUSDz", "entry"),
            FakeDeal(2, 2, t_day_close, 1, 1, 100, 500, 0.01, 95500.0, -0.10, 0.0, 5.00, "BTCUSDz", "tp"),
        ]

        def fake_deals_get(*args, **kwargs):
            if kwargs.get("position") == 500:
                return pos_500
            return range_deals

        with patch("dashboard.mt5_service.ensure_mt5_connected", return_value=True), \
             patch("dashboard.mt5_service.mt5.history_deals_get", side_effect=fake_deals_get):
            trades = get_trades_info("BTCUSDz", "2026-12-01", "2026-12-01")

        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t["type"], "BUY")
        self.assertEqual(t["start_time"], "2026-11-30 22:00:00")
        self.assertEqual(t["end_time"], "2026-12-01 09:15:00")
        self.assertEqual(t["open_price"], 95000.0)
        self.assertEqual(t["close_price"], 95500.0)
        self.assertEqual(t["net_profit"], 4.90)
        self.assertEqual(t["status"], "PROFIT")

    def test_calendar_and_trades_share_local_date(self):
        t_open = int(datetime(2026, 12, 1, 0, 15, 0).timestamp())
        t_close = int(datetime(2026, 12, 1, 0, 45, 0).timestamp())
        deals = [
            FakeDeal(10, 10, t_open, 0, 0, 100, 600, 0.01, 95000.0, 0.0, 0.0, 0.0, "BTCUSDz", "open"),
            FakeDeal(11, 11, t_close, 1, 1, 100, 600, 0.01, 95200.0, 0.0, 0.0, 11.91, "BTCUSDz", "close"),
        ]

        with patch("dashboard.mt5_service.ensure_mt5_connected", return_value=True), \
             patch("dashboard.mt5_service.mt5.history_deals_get", return_value=deals):
            cal = get_pair_calendar_data("BTCUSDz", year=2026, month=12)
            trades = get_trades_info("BTCUSDz", "2026-12-01", "2026-12-01")

        self.assertIn(1, cal["days"])
        self.assertNotIn(30, cal["days"])
        self.assertEqual(cal["days"][1]["trades"], len(trades))
        self.assertEqual(cal["days"][1]["net_pnl"], 11.91)


if __name__ == "__main__":
    unittest.main()
