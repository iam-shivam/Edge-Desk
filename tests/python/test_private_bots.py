"""Offline simulations. No messages leave the test process."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime
import os
import contextlib, io

from edgedesk.market.research import IST
from edgedesk.integrations import private_bots as b
from edgedesk.web import terminal

ENV=dict(TG_TOKEN='1:fake',TG_CHAT='123',TW_SID='AC'+'a'*32,TW_TOKEN='fake',
         WA_FROM='+15551000000',WA_TO='+15552000000',WA_TEMPLATE='HX'+'f'*32)

class BotTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,ENV)
        env.start()
        self.addCleanup(env.stop)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db=b.connect(Path(tmp.name)/'bot.db')
        self.addCleanup(self.db.close)
        self.bot=b.OwnerBot(self.db,'telegram',True)
        self.sent=patch('edgedesk.integrations.private_bots.send').start()
        self.addCleanup(patch.stopall)
        self.t=b.time.time()

    def test_public_mode_without_kite(self):
        args=terminal.parse(['--source','public','--bots','telegram','whatsapp','--updates','telegram'])
        self.assertEqual(args.bots,['telegram','whatsapp'])
        self.assertFalse(args.notify)
        for vals in (['--source','demo','--bots','telegram'],['--snapshot','--bots','telegram'],
                     ['--bots','telegram','--updates','whatsapp']):
            with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit): terminal.parse(vals)

    def test_private_telegram_only_and_restart(self):
        def record(i,who=123,kind='private'):
            return dict(update_id=i,message={'date':self.t,'from':dict(id=who),
                        'chat':dict(id=123,type=kind),'text':'/help'})
        with patch.object(b,'tg',return_value=[record(1,321),record(2,kind='group'),record(3)]) as tg:
            self.bot.inbound()
            other=b.OwnerBot(self.db,'telegram',True)
            other.inbound()
            self.assertEqual(tg.call_args.args[1]['offset'],4)
        self.sent.assert_called_once()
        self.assertNotIn('/help\n',str(self.db.execute('select * from attempts').fetchall()))

    def test_whatsapp_pair_and_dedupe(self):
        msg={'sid':'SMfake','date_sent':'Wed, 23 Dec 2026 06:00:00 +0000','status':'received',
             'from':'whatsapp:'+ENV['WA_TO'],'to':'whatsapp:'+ENV['WA_FROM'],'direction':'inbound','body':'/help'}
        wa=b.OwnerBot(self.db,'whatsapp',False)
        with patch.object(b,'tw',return_value={'messages':[msg,dict(msg,sid='SMother',direction='outbound-api'),
              {**msg,'sid':'SMthird','from':'whatsapp:+919876543210'}]}) as tw,patch('time.time',return_value=b.parsedate_to_datetime(msg["date_sent"]).timestamp()):
            wa.inbound()
            wa.inbound()
            self.assertEqual(tw.call_args.args[0]['To'],msg['to'])
        self.sent.assert_called_once()
        self.assertEqual(self.sent.call_args.args[0],'whatsapp')

    def test_old_messages_ignored_and_stop_revokes(self):
        self.bot.process(1,self.t-7200,'/subscribe')
        self.assertFalse(self.bot.state()[1])
        self.bot.process(2,self.t-7000,'/help')
        self.sent.assert_not_called()
        self.bot.process(3,self.t-1200,'/subscribe')
        self.bot.process(4,self.t-200,'/subscribe')
        self.assertTrue(self.bot.state()[1])
        self.bot.process(5,self.t,'STOP')
        self.assertFalse(self.bot.state()[1])

    def test_owner_opt_in_and_schedule_once(self):
        with patch.object(b,'now',return_value=datetime(2026,12,23,9,35,tzinfo=IST)), \
             patch.object(b.bot_answers,'market_update',return_value='market summary'):
            self.bot.scheduled()
            self.sent.assert_not_called()
            self.bot.process(1,self.t,'/subscribe')
            self.sent.reset_mock()
            self.bot.scheduled()
            b.OwnerBot(self.db,'telegram',True).scheduled()
            self.sent.assert_called_once()
            self.assertTrue(self.sent.call_args.kwargs['scheduled'])

    def test_no_stale_market_summary(self):
        self.bot.process(1,self.t,'updates on')
        self.sent.reset_mock()
        with patch.object(b,'now',return_value=datetime(2026,12,23,12,31,tzinfo=IST)), \
             patch.object(b.bot_answers,'market_update',return_value=''):
            self.bot.scheduled()
        self.sent.assert_not_called()

    def test_eod_freshness_and_calendar(self):
        self.assertIsNone(b.slot(datetime(2026,12,26,9,35)))
        self.assertIsNone(b.slot(datetime(2026,12,23,15,30)))
        self.bot.process(1,self.t,'updates on')
        self.sent.reset_mock()
        with patch.object(b,'now',return_value=datetime(2026,12,23,18,16,tzinfo=IST)), \
             patch.object(b.nse_calls,'scan',return_value=dict(date='2026-12-22',text='old',coverage=6)) as scan:
            self.bot.scheduled()
            self.sent.assert_not_called()
            scan.return_value=dict(date='2026-12-23',text='current',coverage=6)
            b.OwnerBot(self.db,'telegram',True).scheduled()
            self.sent.assert_called_once()
            self.assertIn('current',self.sent.call_args.args[1])

    def test_no_repeat_after_ambiguous_send(self):
        self.sent.side_effect=TimeoutError()
        self.bot.process(3,self.t,'/help')
        self.bot.process(3,self.t,'/help')
        self.sent.assert_called_once()
        self.assertEqual(self.db.execute('select status from attempts').fetchone()[0],'unconfirmed')

    def test_question_can_never_send_from_preview(self):
        with patch.object(b.nse_calls,'scan',return_value={'text':'sample'}):
            self.assertEqual(b.reply('aaj ki trading calls batao'),'sample')
            self.assertIn('chat',b.reply('/subscribe'))
        self.sent.assert_not_called()

class DeliveryTests(unittest.TestCase):
    @patch.dict(os.environ,ENV)
    @patch.object(b,'tw',return_value={'sid':'SMfake'})
    def test_twilio_template_vs_direct(self,tw):
        b.send('whatsapp','answer')
        direct=tw.call_args.args[0]
        self.assertEqual(direct['Body'],'answer')
        self.assertNotIn('ContentSid',direct)
        b.send('whatsapp','one\ntwo',scheduled=True)
        fields=tw.call_args.args[0]
        self.assertNotIn('Body',fields)
        self.assertEqual(json.loads(fields['ContentVariables']),{'1':'one two'})
        self.assertEqual(fields['To'],'whatsapp:'+ENV['WA_TO'])

    @patch.dict(os.environ,{**ENV,'WA_TEMPLATE':''})
    def test_optional_template(self):
        b.validate_config('whatsapp',False)
        with self.assertRaises(ValueError): b.validate_config('whatsapp',True)
