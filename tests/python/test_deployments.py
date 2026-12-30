"""Release and workflow controls. All cloud calls mocked, no reliance on Git or a provider."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from deploy import dispatch, release


def descriptor(version, slot, schema="v1"):
    return dict(slot=slot*32, version=version, commit="a"*40, sha256=slot*64, schema=schema,
                activated=release.now(), revision=2, postings=6, isolated=False)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.bundle = self.root/"bundle.zip"
        self.stage = self.root/"staging"
        self.active = descriptor("one", "a")
        self.previous = descriptor("zero", "b")
        self.report = dict(format=release.REPORT, active=self.active, previous=self.previous, history=[])

    def package(self, extra=None, corrupt=False):
        files = {k:b"test" for k in release.REQUIRED}
        files.update(extra or {})
        manifest = dict(format=release.FORMAT, version="two", commit="c"*40,
                        files={k:release.digest(v) for k,v in files.items()})
        if corrupt:
            files["requirements.txt"] = b"altered"
        with ZipFile(self.bundle, "w") as z:
            z.writestr("manifest.json", release.encode(manifest))
            for name, data in files.items():
                z.writestr(name, data)
        return release.digest(self.bundle.read_bytes())

    def test_allowed_paths_only(self):
        for name in ("../escape.py", "frontend/../file.py", "deploy/host.sh", ".env",
                     "local/paper.sqlite3", "credentials.json", "frontend\\js\\app.js"):
            with self.subTest(name=name), self.assertRaises(release.Refused):
                release.read_bundle(self.bundle, self.package({name:b"x"}))
        self.assertFalse((self.root/"escape.py").exists())

    def test_package_commit_and_file_checks_before_execution(self):
        with patch.object(release, "probe") as probe:
            with self.assertRaisesRegex(release.Refused, "digest mismatch"):
                self.package()
                release.switch(self.stage, self.bundle, "f"*64)
            with self.assertRaisesRegex(release.Refused, "file mismatch"):
                release.switch(self.stage, self.bundle, self.package(corrupt=True))
            with self.assertRaisesRegex(release.Refused, "Commit"):
                release.switch(self.stage, self.bundle, self.package(), commit="e"*40)
            probe.assert_not_called()
        report = release.state(self.stage)
        self.assertIsNone(report["active"])
        self.assertEqual([e["status"] for e in report["history"]], ["failed"]*3)

    def test_lock_and_old_approvals(self):
        with release.locked(self.stage):
            with self.assertRaisesRegex(release.Refused, "busy"):
                release.switch(self.stage, expected="empty")
        release.save(self.stage/"status.json", self.report)
        with self.assertRaisesRegex(release.Refused, "changed"):
            release.switch(self.stage, expected=self.previous["slot"])
        self.assertEqual(release.state(self.stage)["active"], self.active)

    def test_schema_mismatch_blocks_rollback_before_loading_package(self):
        self.previous["schema"] = "older"
        self.stage.mkdir()
        release.save(self.stage/"status.json", self.report)
        with self.assertRaisesRegex(release.Refused, "Schema mismatch"):
            release.switch(self.stage, expected=self.active["slot"])
        self.assertEqual(release.state(self.stage)["active"], self.active)

    def test_probe_failure_leaves_previous_selection_and_records_reason(self):
        slot = self.stage/"slots"/self.active["slot"]
        slot.mkdir(parents=True)
        (slot/"paper.sqlite3").touch()
        release.save(self.stage/"status.json", self.report)
        with patch.object(release, "financial_state", return_value=("v1","before")), \
                patch.object(release, "probe", side_effect=release.Refused("Probe failed.")), \
                self.assertRaisesRegex(release.Refused, "Probe failed"):
            release.switch(self.stage, self.bundle, self.package(), expected=self.active["slot"])
        data = release.state(self.stage)
        self.assertEqual(data["active"], self.active)
        self.assertEqual(data["previous"], self.previous)
        self.assertEqual(data["history"][0]["reason"], "Probe failed.")

    def test_changed_financial_rows_block_activation(self):
        slot = self.stage/"slots"/self.active["slot"]
        slot.mkdir(parents=True)
        (slot/"paper.sqlite3").touch()
        release.save(self.stage/"status.json", self.report)
        with patch.object(release, "financial_state", side_effect=[("v1","old"), ("v1","changed")]), \
                patch.object(release, "probe", return_value={"revision":0, "postings":0}), \
                self.assertRaisesRegex(release.Refused, "Financial rows changed"):
            release.switch(self.stage, self.bundle, self.package())
        self.assertEqual(release.state(self.stage)["active"], self.active)

    def test_missing_pointer_does_not_reinitialize_account(self):
        (self.stage/"slots"/"stale").mkdir(parents=True)
        with self.assertRaisesRegex(release.Refused, "Missing release pointer"):
            release.state(self.stage)

    def test_personal_configuration_and_tokens_are_excluded(self):
        with patch.dict(os.environ, EDGE_DATABASE_URL="secret", KITE_ACCESS_TOKEN="secret",
                        GITHUB_TOKEN="secret", AWS_ACCESS_KEY_ID="secret", PYTHONPATH="secret"):
            self.assertNotIn("secret", release.environment().values())

    def test_added_and_modified_modules_block_service_start(self):
        app = self.root/"app"
        app.mkdir()
        approved = {"main.py":b"example"}
        (app/"main.py").write_bytes(b"example")
        release.verify_installation(app, approved)
        (app/"main.py").write_bytes(b"edited")
        with self.assertRaisesRegex(release.Refused, "differs"):
            release.verify_installation(app, approved)
        (app/"main.py").write_bytes(b"example")
        (app/"extra.py").touch()
        with self.assertRaisesRegex(release.Refused, "Unapproved"):
            release.verify_installation(app, approved)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        instance = "i-"+"1"*17
        self.env = dict(GITHUB_SHA="a"*40, GITHUB_REF="refs/heads/main", GITHUB_REPOSITORY="owner/test",
                        EDGE_OPERATION="deploy", EDGE_EXPECTED="empty", EDGE_RUN_ID="123",
                        EDGE_AWS_INSTANCE=instance, EDGE_AWS_DOCUMENT="EdgeDesk-"+instance,
                        EDGE_AWS_BUCKET="edge-paper-releases-abc")
        self.run = dict(head_sha="a"*40, head_branch="main", event="push", status="completed",
                        conclusion="success", path=".github/workflows/tests.yml")
        self.report = dict(format=release.REPORT, active=descriptor("v2","c"), previous=None, history=[])

    def test_run_must_match_branch_commit_workflow_and_result(self):
        with patch.object(dispatch.subprocess, "check_output", return_value=json.dumps(self.run)):
            dispatch.check_run(self.env)
        for key, value in (("event","pull_request"), ("head_sha","f"*40), ("path","other.yml"),
                           ("head_branch","fork"), ("conclusion","failure"), ("status","queued")):
            with self.subTest(key=key), patch.object(dispatch.subprocess, "check_output",
                    return_value=json.dumps(dict(self.run, **{key:value}))), self.assertRaises(ValueError):
                dispatch.check_run(self.env)

    def test_untrusted_parameters_are_rejected(self):
        for name, value in (("EDGE_OPERATION","exec"), ("EDGE_EXPECTED","x;"), ("EDGE_RUN_ID","../"),
                            ("GITHUB_REF","refs/heads/test"), ("EDGE_AWS_DOCUMENT","AWS-RunShellScript"),
                            ("EDGE_OPERATION","rollback")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                dispatch.validate(dict(self.env, **{name:value}))

    def test_digest_checked_before_s3_then_verified_again_on_host(self):
        path = self.root/"artifact"
        path.mkdir()
        (path/"edge.zip").write_bytes(b"package")
        digest = release.digest(b"package")
        def receipt(value):
            (path/"release.json").write_bytes(release.encode(dict(commit="a"*40,sha256=value)))
        receipt("0"*64)
        with patch.object(dispatch, "aws") as aws, self.assertRaises(ValueError):
            dispatch.dispatch(self.env, self.root)
        aws.assert_not_called()
        receipt(digest)
        self.report["active"]["sha256"] = digest
        responses = [{"ETag":"test"}, {"Command":{"CommandId":"mock"}}, {"Status":"Pending"},
                     {"Status":"Success", "StandardOutputContent":json.dumps(self.report)}]
        with patch.object(dispatch, "aws", side_effect=responses) as aws, patch.object(dispatch.time, "sleep"):
            dispatch.dispatch(self.env, self.root)
        self.assertIn("packages/"+digest+".zip", aws.call_args_list[0].args)
        command = aws.call_args_list[1].args
        self.assertEqual(json.loads(command[command.index("--parameters")+1])["Digest"], [digest])
        self.assertEqual(json.loads((self.root/"staging.release.json").read_bytes()), self.report)

    def test_rollback_cannot_report_success_for_same_slot(self):
        self.env.update(EDGE_OPERATION="rollback", EDGE_EXPECTED="c"*32)
        responses = [{"Command":{"CommandId":"mock"}},
                     {"Status":"Success", "StandardOutputContent":json.dumps(self.report)}]
        with patch.object(dispatch, "aws", side_effect=responses) as aws, self.assertRaises(ValueError):
            dispatch.dispatch(self.env, self.root)
        self.assertEqual(aws.call_args_list[0].args[0],"ssm")
        self.assertFalse((self.root/"staging.release.json").exists())

    def test_ssm_failure_produces_no_success_report(self):
        self.env.update(EDGE_OPERATION="status")
        with patch.object(dispatch, "aws", side_effect=[{"Command":{"CommandId":"mock"}},{"Status":"Failed"}]), \
                self.assertRaises(ValueError):
            dispatch.dispatch(self.env, self.root)
        self.assertFalse((self.root/"staging.release.json").exists())


class DashboardTests(unittest.TestCase):
    def test_deployments_read_only_and_slot_bound(self):
        try:
            from fastapi.testclient import TestClient
            from edgedesk.web.paper_api import create_app
            from edgedesk.trading.paper_store import PaperStore, database_engine
        except (ImportError, RuntimeError):
            if os.getenv("EDGE_REQUIRE_API"):
                raise
            self.skipTest("Requires optional API dependencies")
        root = Path(self.enterContext(TemporaryDirectory()))
        engine = database_engine(root/"demo.sqlite3")
        self.addCleanup(engine.dispose)
        app = create_app(store=PaperStore(engine), run_dashboard=False, run_outbox_worker=False,
                         run_close_worker=False, run_experiment_worker=False, run_risk_worker=False)
        route = "/api/v1/ops/deployments"
        with TestClient(app, base_url="http://127.0.0.1:8787") as client:
            self.assertEqual(client.get(route).json(), {"managed":False})
            app.state.deployment_file = root/"status.json"
            app.state.deployment_slot = "a"*32
            self.assertEqual(client.get(route).status_code, 503)
            active = descriptor("first","a")
            release.save(app.state.deployment_file, dict(format=release.REPORT, active=dict(active, hidden="secret"),
                                                       previous=None, history=[], private="secret"))
            data = client.get(route).json()
            self.assertTrue(data["managed"])
            self.assertEqual(data["active"], active)
            self.assertNotIn("secret", str(data))
            self.assertIn(client.post(route, json={}).status_code, (403, 405))
            app.state.deployment_slot = "b"*32
            self.assertEqual(client.get(route).status_code, 503)
