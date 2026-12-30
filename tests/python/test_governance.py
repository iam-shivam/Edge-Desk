"""Local approval and package boundaries. No network or actual infrastructure."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import platform
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from deploy import govern, release
from edgedesk.operations import governance as gov, supply
from tests.python.test_canary import simulation

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    Ed25519PrivateKey = None


def plan():
    def wheel(name, direct):
        return dict(metadata=dict(name=name, version="1.0"), requested=direct, download_info={
            "url":"https://example.invalid/private/wheel.whl?hidden=secret",
            "archive_info":{"hashes":{"sha256":"1"*64}}})
    return dict(version="1",environment=dict(implementation_name=sys.implementation.name,
                python_version=f"{sys.version_info[0]}.{sys.version_info[1]}",
                sys_platform=sys.platform,platform_machine=platform.machine()),
                install=[wheel("root_pkg",True),wheel("leaf",False)])


PINS = b"root-pkg[extra]==1.0\n"


class InventoryTests(unittest.TestCase):
    def test_resolved_roots_transitives_and_hashes(self):
        packages=supply.inventory(plan(),PINS)["packages"]
        lock=supply.lockfile(packages,PINS).decode()
        self.assertIn("root-pkg[extra]==1.0",lock)
        self.assertEqual(lock.count("--hash=sha256:"),2)
        report=supply.sbom("a"*40,"b"*64,packages,{"requirements.txt":"c"*64})
        self.assertEqual(report["bomFormat"],"CycloneDX")
        self.assertEqual(len(report["components"]),3)
        self.assertNotIn("secret",str(report))

    def test_bad_resolutions_blocked(self):
        for pins in (b"root-pkg>=1.0",b"root-pkg==2.0",b"missing==1.0"):
            with self.assertRaises(supply.Refused):
                supply.inventory(plan(),pins)
        for corrupt in (lambda d:d.append(d[0]),lambda d:d[0].update(is_direct=True),
                        lambda d:d[0].update(is_yanked=True),lambda d:d[0].update(requested=False),
                        lambda d:d[0]["download_info"].update(url="https://host/code.tar.gz"),
                        lambda d:d[1]["download_info"]["archive_info"]["hashes"].update(sha256="a")):
            data=plan()
            corrupt(data["install"])
            with self.assertRaises(supply.Refused):
                supply.inventory(data,PINS)

    def test_advisory_coverage(self):
        packages=supply.inventory(plan(),PINS)["packages"]
        items=[dict(name=p["name"],version="1.0",vulns=[]) for p in packages]
        for wrong in (items[:1],items*2,[dict(items[0],skip_reason="missing"),items[1]]):
            with self.assertRaises(supply.Refused):
                supply.audit_report({"dependencies":wrong},packages)
        items[0]["vulns"].append({"id":"TEST-1"})
        self.assertEqual(supply.audit_report({"dependencies":items},packages)["findings"][0]["advisory"],"TEST-1")


@unittest.skipUnless(Ed25519PrivateKey,"Install the optional paper dependencies")
class GovernanceTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.root=self.home/"stage"
        self.builder=Ed25519PrivateKey.generate()
        self.reviewer=Ed25519PrivateKey.generate()
        self.rules=govern.enroll(self.root,gov.public(self.builder),gov.public(self.reviewer),True)
        self.bundle=self.home/"edge.zip"
        files={name:b"fixture" for name in release.REQUIRED}
        files["requirements.txt"]=PINS
        metadata=dict(format=release.FORMAT,version="test",commit="3"*40,
                      files={k:supply.digest(v) for k,v in files.items()})
        with ZipFile(self.bundle,"w") as archive:
            archive.writestr("manifest.json",supply.encode(metadata))
            for path,content in files.items():
                archive.writestr(path,content)
        self.receipt=dict(commit=metadata["commit"],version="test",sha256=supply.digest(self.bundle.read_bytes()),files=len(files))
        self.canary=simulation()
        self.canary["candidate"]={k:self.receipt[k] for k in ("commit","sha256")}
        self.identity=self.propose()

    def propose(self):
        self.evidence = self.home/gov.uuid4().hex
        return govern.propose(self.root,self.builder,self.bundle,self.receipt,plan(),self.canary,
                              self.evidence,offline=True)

    def test_verify_portable_evidence_and_reject_modified_sbom(self):
        signed=self.home/"review.approval.json"
        release.save(signed,self.signed())
        data=govern.verify_files(self.bundle,self.evidence,self.rules,signed)
        self.assertEqual(data["decision"],"approve")
        self.assertTrue(data["authentic"])
        with (self.evidence/"release.cdx.json").open("ab") as f:
            f.write(b" ")
        with self.assertRaises(supply.Refused):
            govern.verify_files(self.bundle,self.evidence,self.rules,signed)

    def signed(self,choice="approve"):
        return govern.review(self.root,self.identity,self.reviewer,choice,"Checked the paper report")

    def test_encrypted_signer_roundtrip_and_overwrite_guard(self):
        path=self.home/"private.pem"
        with patch.object(govern,"getpass",return_value=gov.uuid4().hex):
            result=govern.keygen(path)
            self.assertIn(b"BEGIN ENCRYPTED PRIVATE KEY",path.read_bytes())
            public=gov.public(govern.unlock(path))
            self.assertEqual(public,path.with_suffix(".pub").read_text())
            self.assertEqual(gov.fingerprint(public),result["fingerprint"])
            with self.assertRaises(supply.Refused):
                govern.keygen(path)
        with patch.object(govern,"getpass",return_value=gov.uuid4().hex), self.assertRaises(ValueError):
            govern.unlock(path)

    def test_distinct_keys_and_non_replaceable_policy(self):
        with self.assertRaises(supply.Refused):
            gov.policy_for(gov.public(self.builder),gov.public(self.builder))
        with self.assertRaises(supply.Refused):
            govern.enroll(self.root,gov.public(self.reviewer),gov.public(self.builder))
        with self.assertRaises(supply.Refused):
            govern.review(self.root,self.identity,self.builder,"approve","Same key")
        path=self.root/"governance"/"policy.json"
        release.save(path,dict(self.rules,reviewer=gov.public(Ed25519PrivateKey.generate())))
        with self.assertRaises(supply.Refused):
            gov.summary(self.root)

    def test_signature_scope_and_replay(self):
        approval=self.signed()
        for value in (dict(approval,signature="0"*128),
                      dict(approval,payload=dict(approval["payload"],choice="reject")),
                      dict(approval,payload=dict(approval["payload"],request=self.propose()))):
            with self.assertRaises(supply.Refused):
                gov.record(self.root,value,"risk")
        self.assertFalse(gov.record(self.root,approval,"risk")["replayed"])
        self.assertTrue(gov.record(self.root,approval,"risk")["replayed"])
        self.assertEqual(gov.summary(self.root)["items"][-1]["status"],"approved")

    def test_disagreeing_reviewers_do_not_overwrite(self):
        def record(signed):
            try:
                return gov.record(self.root,signed,"risk")["choice"]
            except supply.Refused:
                return "blocked"
        choices=[self.signed(),self.signed("reject")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(record,choices))
        self.assertEqual(result.count("blocked"),1)

    def test_unapproved_and_rejected_cannot_activate(self):
        with patch.object(release,"probe") as probe:
            with self.assertRaises(supply.Refused):
                govern.apply(self.root,self.identity)
            gov.record(self.root,self.signed("reject"),"checker")
            with self.assertRaises(supply.Refused):
                govern.apply(self.root,self.identity)
            with self.assertRaises(release.Refused):
                release.switch(self.root,self.bundle,self.receipt["sha256"])
            probe.assert_not_called()
        self.assertIsNone(release.state(self.root)["active"])

    def test_tampered_archive_and_decision_fail_closed(self):
        gov.record(self.root,self.signed(),"checker")
        path=self.root/"governance"/(self.identity+".zip")
        path.write_bytes(path.read_bytes()+b"x")
        with self.assertRaises(release.Refused):
            govern.apply(self.root,self.identity)
        with gov.database(self.root,True) as db:
            db.execute("UPDATE reviews SET decision=?",(b'{"payload":{},"signature":"abc"}',))
        with self.assertRaises(supply.Refused):
            gov.summary(self.root)

    def test_expired_wrong_action_and_stale_slot(self):
        gov.record(self.root,self.signed(),"checker")
        rules, envelope, _, package=govern.inspect(self.root,self.identity)
        body=envelope["payload"]
        meta,files,_=release.read_bundle(package,body["sha256"])
        def authorize(action="deploy",state=None):
            return gov.authorize(self.root,state or release.state(self.root),self.identity,action,body["sha256"],meta,files)
        self.assertIn(b"--hash",authorize())
        with self.assertRaises(supply.Refused):
            authorize("rollback")
        with patch.object(gov.time,"time",return_value=body["expires"]):
            with self.assertRaises(supply.Refused):
                authorize()
            self.assertEqual(gov.summary(self.root)["items"][0]["status"],"expired")
        with self.assertRaises(supply.Refused):
            authorize(state=dict(release.state(self.root),active=dict(slot="9"*32,sha256="8"*64)))

    def test_no_canary_substitution_or_unsigned_sbom(self):
        _, envelope, _, _=govern.inspect(self.root,self.identity)
        altered=deepcopy(envelope)
        altered["payload"]["sbom"]="6"*64
        with self.assertRaises(supply.Refused):
            gov.verify_request(altered,self.rules)
        self.canary["candidate"]={"commit":"c"*40,"sha256":"d"*64}
        with self.assertRaises(ValueError):
            self.propose()

    def test_strict_policy_refuses_offline_and_findings(self):
        strict=self.home/"strict"
        govern.enroll(strict,gov.public(self.builder),gov.public(self.reviewer))
        args=(strict,self.builder,self.bundle,self.receipt,plan(),self.canary,self.home/"bad")
        with self.assertRaisesRegex(supply.Refused,"live audit"):
            govern.propose(*args,offline=True)
        scan={"dependencies":[dict(name="root-pkg",version="1.0",vulns=[{"id":"TEST-1"}]),
                              dict(name="leaf",version="1.0",vulns=[])]}
        with patch.object(govern,"scan",return_value=scan), self.assertRaisesRegex(supply.Refused,"audit failed"):
            govern.propose(*args)
        self.assertFalse(gov.summary(strict)["items"])

    def test_rollback_requires_a_new_approval_for_the_previous_zip(self):
        state=release.state(self.root)
        state["active"]=dict(slot="4"*32,sha256="5"*64,version="new",schema="v1",isolated=True)
        state["previous"]=dict(slot="6"*32,sha256=self.receipt["sha256"],version="test",
                               commit=self.receipt["commit"],schema="v1",isolated=True)
        release.save(self.root/"status.json",state)
        slot=self.root/"slots"/state["active"]["slot"]
        slot.mkdir(parents=True)
        (slot/"paper.sqlite3").touch()
        packages=self.root/"packages"
        packages.mkdir()
        (packages/(self.receipt["sha256"]+".zip")).write_bytes(self.bundle.read_bytes())
        with self.assertRaises(release.Refused):
            release.switch(self.root,expected=state["active"]["slot"])
        self.identity=govern.propose(self.root,self.builder,self.bundle,self.receipt,plan(),
                                     self.canary,self.home/"rollback",action="rollback",offline=True)
        gov.record(self.root,self.signed(),"checker")
        with patch.object(release,"provision") as install, \
             patch.object(release,"probe",return_value=dict(revision=0,postings=1)), \
             patch.object(release,"financial_state",return_value=("v1","ok")):
            active=govern.apply(self.root,self.identity)
        self.assertIn(b"--hash",install.call_args.args[1])
        self.assertEqual(active["operation"],"rollback")
        self.assertEqual(active["sha256"],state["previous"]["sha256"])
        self.assertEqual(gov.summary(self.root)["items"][0]["status"],"active")
        with self.assertRaises(release.Refused):
            govern.apply(self.root,self.identity)

    def test_late_expiration_keeps_pointer(self):
        gov.record(self.root,self.signed(),"checker")
        original=gov.authorize
        def expire(*args,**kwargs):
            data=original(*args,**kwargs)
            if verify.call_count>1:
                raise supply.Refused("Expired")
            return data
        with patch.object(gov,"authorize",side_effect=expire) as verify, \
             patch.object(release,"provision"),patch.object(release,"probe",return_value=dict(revision=0,postings=1)), \
             patch.object(release,"financial_state",return_value=("v1","ok")),self.assertRaises(release.Refused):
            govern.apply(self.root,self.identity)
        self.assertEqual(verify.call_count,2)
        self.assertIsNone(release.state(self.root)["active"])

    def test_http_review_requires_signed_file_and_csrf(self):
        try:
            from fastapi.testclient import TestClient
            from edgedesk.web.paper_api import create_app
            from edgedesk.trading.paper_store import PaperStore,database_engine
        except ImportError:
            if os.getenv("EDGE_REQUIRE_API"):
                raise
            self.skipTest("Install API tests")
        engine=database_engine(self.home/"book.sqlite3")
        self.addCleanup(engine.dispose)
        app=create_app(store=PaperStore(engine),run_dashboard=False,run_outbox_worker=False,
                       run_risk_worker=False,run_close_worker=False,run_experiment_worker=False)
        app.state.deployment_file=self.root/"status.json"
        path="/api/v1/ops/governance"
        with TestClient(app,base_url="http://127.0.0.1:8787") as client:
            response=client.get(path).json()
            self.assertEqual(response["report"]["items"][0]["status"],"pending")
            self.assertNotIn("signature",str(response))
            headers={"Idempotency-Key":"decision-test"}
            signed=self.signed()
            self.assertEqual(client.post(path+"/decision",json=signed,headers=headers).status_code,403)
            headers["X-Edge-CSRF"]=response["csrf"]
            self.assertNotEqual(client.post(path+"/decision",json={"choice":"approve"},headers=headers).status_code,200)
            result=client.post(path+"/decision",json=signed,headers=headers)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(client.get(path).json()["report"]["items"][0]["status"],"approved")
            app.state.release_admin_scope=False
            self.assertEqual(client.get(path).status_code,403)
