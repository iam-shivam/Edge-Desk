"""Offline contracts for Hinglish requests and dated NSE market updates."""
from datetime import datetime, timedelta
from unittest.mock import Mock, patch
import unittest
from edgedesk.integrations import bot_answers as bot


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.t = datetime(2026,12,23,12,30,tzinfo=bot.nse.IST)
        stamp = (self.t-timedelta(minutes=4)).isoformat()
        self.book = dict(stamp=stamp,errors=[],rows=[
            dict(symbol=s,price=100,change=c,stamp=stamp)
            for s,c in [('TESTA',1),('TESTB',-2),('TESTC',3)]])
        for key, val in [('now',self.t),('movers',self.book),('research',{})]:
            p = patch.object(bot.nse,key,return_value=val)
            setattr(self,key,p.start())
            self.addCleanup(p.stop)

    def test_help_and_safety(self):
        self.assertIn('/calls',bot.answer('/start@MyBot'))
        for bad in ('INFY aur TCS','/stock ../../secrets','2 years TCS','5 din INFY','x'*261):
            self.assertTrue(bot.answer(bad))
        self.movers.assert_not_called()
        self.research.assert_not_called()

    def test_periods(self):
        for text,sym,m in [('Infosys ka 3 mahine ka trend batao','INFY',3),
                            ('/stock M&M 1y','M&M',12),('NSE:SBIN 1 month','SBIN',1),
                            ('/stock BAJAJ-AUTO 6m','BAJAJ-AUTO',6),
                            ('HDFC Bank ka bhav','HDFCBANK',3),
                            ('TCS bonus history','TCS',60),('reliance 3 saal','RELIANCE',36)]:
            with self.subTest(text=text):
                bot.answer(text)
                self.research.assert_called_with(sym,m)

    def test_stock_report(self):
        bars=[[f'2026-11-{i:02d}',100,101,99,100,100] for i in range(1,21)]
        bars.append(['2026-11-21',101,104,101,103,200])
        self.research.return_value=dict(symbol='RELIANCE',bars=bars,
            actions=[dict(type='DIVIDEND',detail='Dividend '+('a'*100),date='2025-01-01')]*50+
                    [dict(type='BONUS',detail='Bonus 1:1',date='2024-10-28')])
        reply=bot.answer('5 saal ka data dekh kar RELIANCE ka trend, volume aur split/bonus history dikhao')
        self.research.assert_called_once_with('RELIANCE',60)
        for term in ['live nahi','2026-11-21','upar','2.00×','Bonus 1:1','raw']:
            self.assertIn(term,reply)
        self.assertLess(len(reply),1024)

    def test_hinglish_movers(self):
        result=bot.answer('Aaj kin stocks mein sabse bada move ho raha hai aur kyun?')
        for word in ['delayed','23 Dec 2026','TESTC','TESTB','wajah confirm nahi']:
            self.assertIn(word,result)
        self.assertLess(result.index('TESTC'),result.index('TESTA'))
        self.assertNotIn('TESTA',bot.answer('top 1 gainers'))
        self.assertNotIn('TESTB',bot.answer('/gainers'))
        self.assertNotIn('TESTC',bot.answer('/losers'))

    def test_calls(self):
        calls=Mock(return_value='Paper-only')
        for q in ('/calls','Aaj ki trading calls batao','Signal dikhao'):
            self.assertEqual(bot.answer(q,calls),'Paper-only')
        self.assertEqual(calls.call_count,3)
        self.assertIn('signal',bot.answer('/calls'))
        self.research.assert_not_called()

    def test_guard_automatic_updates(self):
        self.assertIn('Gainers',bot.market_update(self.book))
        self.movers.assert_not_called()
        for payload in ({},dict(self.book,errors=['partial']),dict(self.book,rows=[]),
                        dict(self.book,rows=[self.book['rows'][0]]),
                        dict(self.book,stamp=self.t.isoformat())):
            self.assertEqual(bot.market_update(payload),'')
        for age in (timedelta(minutes=22),timedelta(days=1),-timedelta(hours=1)):
            self.now.return_value=self.t+age
            self.assertEqual(bot.market_update(),'')
        self.now.return_value=self.t+timedelta(days=1)
        self.assertIn('Purana',bot.answer('/movers'))

    def test_safe_outage(self):
        self.movers.side_effect=OSError('token SECRET')
        self.assertEqual(bot.market_update(),'')
        self.assertEqual(bot.answer('/movers'),bot.UNAVAILABLE)
        self.research.side_effect=ValueError('SECRET')
        self.assertNotIn('SECRET',bot.answer('INFY ka price'))
