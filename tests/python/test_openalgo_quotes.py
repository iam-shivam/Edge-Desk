"""OpenAlgo mock contracts. No broker or live credentials involved."""
from datetime import datetime, timedelta
import json
import os
import unittest
from unittest.mock import patch

from edgedesk.integrations import openalgo_quotes as oa


def row(symbol, **fields):
    return dict(symbol=symbol, exchange="NSE", data=fields)


@patch.dict(os.environ, {"EDGE_OPENALGO_KEY": "synthetic-key"})
@patch("edgedesk.integrations.openalgo_quotes.http.client.HTTPConnection")
class OpenAlgoTests(unittest.TestCase):
    def response(self, http, body, status=200):
        resp = http.return_value.getresponse.return_value.__enter__.return_value
        resp.status = status
        resp.read.return_value = body if isinstance(body, bytes) else json.dumps(body).encode()
        result = oa.fetch()
        self.assertNotIn("synthetic-key", json.dumps(result, allow_nan=False))
        return result

    def test_off_without_key(self, http):
        os.environ["EDGE_OPENALGO_KEY"] = " "
        result = oa.fetch()
        http.assert_not_called()
        self.assertEqual(result["status"], "Off")
        self.assertEqual(result["missing"], list(oa.SYMS))

    def test_loopback_batch_and_order(self, http):
        items = [row(s, ltp="105.25", prev_close=100, volume=8732,
                     bid=105, ask=105.5, private="synthetic-key") for s in reversed(oa.SYMS)]
        result = self.response(http, dict(status="success", results=items))
        http.assert_called_once_with("127.0.0.1", 5000, timeout=8)
        http.return_value.close.assert_called_once()
        method, path, body, _ = http.return_value.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/v1/multiquotes"))
        self.assertEqual(json.loads(body), dict(apikey="synthetic-key", symbols=[
            dict(exchange="NSE", symbol=s) for s in oa.SYMS]))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(datetime.fromisoformat(result["received"]).utcoffset(),
                         timedelta(hours=5, minutes=30))
        self.assertEqual([r["symbol"] for r in result["rows"]], list(oa.SYMS))
        self.assertEqual(result["rows"][0]["change"], 5.25)

    def test_partial_or_bad_symbol(self, http):
        bad = dict(symbol="TCS", exchange="NSE", error="synthetic-key")
        items = [bad, None, row("INFY", ltp=10, prev_close=0, bid=0, ask=-1, volume=0),
                 row("OUTSIDE", ltp=1), row("SBIN", ltp="NaN"),
                 row("HDFCBANK", ltp=True), row("RELIANCE", ltp=9),
                 row("RELIANCE", ltp=11), dict(row("TCS", ltp=12), exchange="BSE")]
        result = self.response(http, dict(status="success", results=items))
        self.assertEqual(result["status"], "Partial")
        self.assertEqual(result["rows"], [dict(symbol="INFY", ltp=10, prev_close=None,
                                               bid=None, ask=None, volume=0, change=None)])
        self.assertEqual(result["missing"], [s for s in oa.SYMS if s != "INFY"])

    def test_no_redirect_or_error_echo(self, http):
        for code, value in [(301, {}), (401, {}), (200, {"status":"error","message":"synthetic-key"}),
                            (200, b"not JSON"), (200, b" " * (oa._LIMIT + 1)),
                            (200, dict(status="success", results="unexpected"))]:
            http.reset_mock()
            result = self.response(http, value, code)
            http.return_value.request.assert_called_once()
            self.assertEqual(result["status"], "Unavailable")
            self.assertEqual(result["rows"], [])

    def test_timeout(self, http):
        http.return_value.request.side_effect = TimeoutError("synthetic-key")
        self.assertEqual(oa.fetch()["status"], "Unavailable")
        http.return_value.close.assert_called_once()
