"""No network, credentials, databases or message delivery."""
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from edgedesk.integrations import nse_calls as calls
from edgedesk.market.research import IST


def fixture(symbol='AAA', close=110, volume=150, end=date(2026, 12, 23)):
    rows = []
    while len(rows) < 25:
        if end.weekday() < 5:
            rows.append([end.isoformat(), 100, 105, 95, 101, 100])
        end -= timedelta(days=1)
    rows.reverse()
    rows[-1][2:] = [max(105, close), min(95, close), close, volume]
    return dict(symbol=symbol, bars=rows, errors=[], actions=[], excluded=[])


def scan(*reports, hour=18):
    feed = {r['symbol']:r for r in reports}
    clock = datetime(2026, 12, 23, hour, tzinfo=IST)
    with patch.object(calls, 'SYMS', feed), patch.object(calls, 'now', return_value=clock), \
            patch.object(calls.nse_mcp, 'research', side_effect=reports) as query:
        result = calls.scan()
        query.assert_called_with(reports[-1]['symbol'], 3, max_age=600 if hour >= 16 else 3600)
        json.dumps(result, allow_nan=False)
        return result


class EndOfDayTests(unittest.TestCase):
    def test_both_directions_and_exact_volume_threshold(self):
        report = scan(fixture(), fixture('BBB', 93, 200))
        self.assertEqual(report['date'], '2026-12-23')
        self.assertEqual(report['coverage'], 2)
        self.assertEqual(report['signals'], [
            dict(symbol='AAA', side='UP', close=110, level=105, rv=1.5),
            dict(symbol='BBB', side='DOWN', close=93, level=95, rv=2.0)])
        self.assertIn('invalid', report['text'])
        self.assertFalse(report['errors'])

    def test_no_volume_or_boundary_equality(self):
        r = scan(fixture(close=105), fixture('BBB', 95), fixture('CCC', 110, 149))
        self.assertEqual(r['coverage'], 3)
        self.assertEqual(r['signals'], [])

    def test_no_lookahead(self):
        r = scan(fixture(), hour=12)
        self.assertEqual(r['date'], '2026-12-22')
        self.assertFalse(r['signals'])
        self.assertIn('Pichhle session', r['text'])

    def test_skip_event_in_window_only(self):
        a, b = fixture(), fixture('BBB')
        a['actions'].append({'date':a['bars'][-21][0], 'type':'BONUS'})
        b['actions'].append({'date':b['bars'][-22][0], 'type':'SPLIT'})
        r = scan(a, b)
        self.assertEqual(r['coverage'], 1)
        self.assertEqual(r['signals'][0]['symbol'], 'BBB')

    def test_mismatched_sessions_and_explicit_gaps(self):
        a, b, c = fixture(), fixture('BBB'), fixture('CCC')
        a['bars'].pop(-8)
        b['bars'].pop()
        r = scan(a, b, c)
        self.assertEqual(r['coverage'], 1)
        self.assertEqual(r['signals'][0]['symbol'], 'CCC')
        c['excluded'].append(c['bars'].pop(-3)[0])
        self.assertEqual(scan(c)['coverage'], 0)

    def test_bad_data_does_not_create_calls(self):
        a, b, c, d = fixture(), fixture('BBB'), fixture('CCC'), fixture('DDD')
        a['errors'].append('Corporate action data missing')
        b['bars'][-1][4] = float('nan')
        c['bars'][-3][-1] = 0
        d['bars'].append(d['bars'][-1])
        r = scan(a,b,c,d)
        self.assertFalse(r['signals'])
        self.assertEqual(r['coverage'], 0)
        self.assertTrue(r['errors'])

    def test_outage_does_not_leak_exception(self):
        with patch.object(calls.nse_mcp, 'research', side_effect=OSError('private details')):
            r = calls.scan()
        self.assertFalse(r['date'])
        self.assertEqual(r['coverage'], 0)
        self.assertNotIn('private details', str(r))

    def test_stale_or_calendar_gap(self):
        self.assertFalse(scan(fixture(end=date(2026,12,11)))['signals'])
        a = fixture()
        del a['bars'][-6:-2]
        self.assertIn('Long calendar gap', scan(a)['errors'])

    def test_message_length(self):
        r = scan(*(fixture(s) for s in calls.SYMS))
        self.assertEqual(len(r['signals']), 6)
        self.assertLessEqual(len(r['text']), 1100)
