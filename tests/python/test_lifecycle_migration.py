"""Upgrade and restart tests on a disposable 0025 database."""
import gc
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    from alembic import command
    from alembic.config import Config
    from edgedesk.paths import ROOT
    from edgedesk.settlement import clearing_store, lifecycle_store, lifecycle_outbox, lifecycle_worker
    from edgedesk.trading import fix_store
    from edgedesk.trading.paper_store import database_engine, transaction, PaperStore
    from edgedesk.trading import fix_api
except ImportError as exc:
    raise unittest.SkipTest("Optional Paper Desk dependencies required") from exc


class UpgradeTests(unittest.TestCase):
    def test_upgrade_reconstructs_partial_delivery_without_reposting(self):
        with tempfile.TemporaryDirectory() as td:
            engine = database_engine(Path(td)/"old.sqlite3")
            def migrate(revision):
                cfg = Config(str(ROOT/"alembic.ini"))
                with transaction(engine, True) as db:
                    cfg.attributes["connection"] = db
                    command.upgrade(cfg, revision)
            try:
                migrate("0025_margin_collateral")
                from pydantic import TypeAdapter
                def submit(payload, key):
                    def change(book):
                        item = TypeAdapter(fix_api.Ticket).validate_python(dict(
                            session=book.id,expected=book.session.incoming,**payload))
                        return fix_api.act(book,item,key)
                    return fix.run("personal",change)[0]
                fix = fix_store.Store(engine,"demo",publish=clearing_store.publish)
                # Simulate the previous publisher, which only had FIX and clearing.
                with patch.object(lifecycle_outbox,"broker",return_value=None), patch.object(
                        lifecycle_outbox,"cleared",return_value=None):
                    submit(dict(action="logon"),"one")
                    book = submit(dict(action="new",symbol="INFY",kind="2",side="1",
                                       qty=40,tif="1",price=10000),"two")
                    def post(key=None, **kw):
                        args = dict(expected=1 if key=="lock" else 2, archived=False, **kw) if key else None
                        return clearing_store.run(engine,"demo","personal",book.epoch,args,key)
                    due = post()["pending"][0]["due"]
                    post("lock",action="lock",due=due)
                    original = post("settle",action="deliver",batch=1,percent=50,day=due)
                migrate("head")
                PaperStore(engine).start()
                lifecycle_worker.Worker(engine,"demo").scan()
                r = lifecycle_store.run(engine,"demo","personal")
                self.assertEqual(r["phase"],"CURRENT")
                self.assertEqual((r["risk"]["market"],r["settled"]["INFY"],r["outstanding"]["INFY"]),
                                 (400000,20,20))
                self.assertEqual(post()["ledger"],original["ledger"])
                from edgedesk.settlement import accounting_store
                from edgedesk.trading.paper_store import Conflict
                history = accounting_store.run(engine,"demo","personal")
                self.assertEqual(history["status"],"OK")
                self.assertEqual(len(history["cuts"]),1)
                self.assertTrue(history["cuts"][0]["legacy"])
                self.assertEqual(history["revised"]["settled"]["INFY"],20)
                with self.assertRaises(Conflict):
                    accounting_store.run(engine,"demo","personal",through=0)
                migrate("head")
                self.assertEqual(lifecycle_store.run(engine,"demo","personal")["tail"],r["tail"])
            finally:
                engine.dispose()
                gc.collect()
