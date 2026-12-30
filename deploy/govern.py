"""Local release governance for a dedicated paper stage. No private keys in the API."""
import argparse
from getpass import getpass, GetPassWarning
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import warnings
from uuid import uuid4
from zipfile import BadZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy import release
from edgedesk.operations import governance as gov, supply
from edgedesk.operations.supply import need, digest, encode

DEFAULT = ROOT/"local"/"governed-stage"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        output.write(data)


def password(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        value = getpass(prompt)
    need(len(value) >= 12, "Use at least 12 characters.")
    return value.encode()


def keygen(path):
    from cryptography.hazmat.primitives import serialization as ser
    need(path.suffix == ".pem" and not path.with_suffix(".pub").exists(), "Choose a new .pem key path.")
    secret = password("New private key passphrase: ")
    need(secret == password("Repeat passphrase: "), "Passphrases differ.")
    key = gov.crypto()[0].Ed25519PrivateKey.generate()
    data = key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.PKCS8,ser.BestAvailableEncryption(secret))
    path.parent.mkdir(parents=True,exist_ok=True)
    with os.fdopen(os.open(path, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(data)
    write(path.with_suffix(".pub"),gov.public(key).encode())
    return dict(fingerprint=gov.fingerprint(gov.public(key)))


def unlock(path):
    from cryptography.hazmat.primitives import serialization as ser
    key = ser.load_pem_private_key(path.read_bytes(),password=password("Signing key passphrase: "))
    need(isinstance(key,gov.crypto()[0].Ed25519PrivateKey),"Use an Ed25519 private key.")
    return key


def enroll(root, builder, reviewer, offline=False):
    rules = gov.policy_for(builder,reviewer,offline=offline)
    with release.locked(root):
        gov.initialize(root,rules,release.state(root),release.save)
    return rules


def scan(lock):
    with TemporaryDirectory(prefix="edge-audit-") as tmp:
        path = Path(tmp)/"runtime.lock"
        output = Path(tmp)/"audit.json"
        path.write_bytes(lock)
        result = subprocess.run([sys.executable,"-B","-m","pip_audit","--no-deps","--disable-pip","--strict",
                                 "--progress-spinner","off","--format","json","-r",str(path),"-o",str(output)],
                                timeout=300,stdin=subprocess.DEVNULL)
        need(result.returncode in (0,1) and output.exists(),"Dependency scanner unavailable.")
        data = gov.read_json(output,8_000_000)
        need(result.returncode == 0 or any(p.get("vulns") for p in data["dependencies"]),
             "Dependency scanner failed.")
        return data


def inventory(bundle, receipt, plan, path, *, audit=True):
    metadata, files, raw = release.read_bundle(bundle, receipt["sha256"])
    need(metadata["commit"] == receipt["commit"] and metadata["version"] == receipt["version"]
         and len(files) == receipt["files"], "Build receipt mismatch.")
    resolved = supply.inventory(plan,files["requirements.txt"])
    packages = resolved["packages"]
    locked = supply.lockfile(packages,files["requirements.txt"])
    sbom = supply.sbom(metadata["commit"],receipt["sha256"],packages,metadata["files"])
    write(path/"runtime.lock",locked)
    write(path/"release.cdx.json",encode(sbom))
    check = (supply.audit_report(scan(locked),packages) if audit else
             dict(scanned=False,covered=0,findings=[]))
    write(path/"audit-summary.json",encode(check))
    need(not check["findings"],"Dependency audit failed. Inspect audit-summary.json.")
    return dict(**resolved, audit=check, lock=digest(locked),sbom=digest(encode(sbom)),
                sha256=receipt["sha256"], version=metadata["version"], commit=metadata["commit"],
                files=len(files)), raw


def verify_files(bundle, evidence, rules, decision=None):
    """Independently authenticate a portable evidence directory against external trust."""
    envelope = gov.read_json(evidence/"request.sig.json")
    body = gov.verify_request(envelope,rules)
    manifest, files, _ = release.read_bundle(bundle, body["sha256"])
    approved_lock = gov.check_sources(body,manifest,files)
    need((evidence/"runtime.lock").read_bytes() == approved_lock and
         digest((evidence/"release.cdx.json").read_bytes()) == body["sbom"] and
         gov.read_json(evidence/"audit-summary.json") == body["audit"], "Modified release evidence.")
    choice = None
    if decision:
        choice = gov.verify_decision(gov.read_json(decision,4096),envelope,rules)["choice"]
    return dict(authentic=True,request=body["id"],commit=body["commit"],sha256=body["sha256"],
                scanned=body["audit"]["scanned"],decision=choice,expired=int(time.time()) >= body["expires"])


def propose(root, private, bundle, receipt, plan, canary, output, action="deploy", offline=False):
    state = release.state(root)
    rules = gov.policy(root,state)
    need(gov.public(private) == rules["builder"],"Wrong builder identity.")
    need(not offline or not rules["require_scan"],"This policy requires a live audit.")
    evidence, raw = inventory(bundle,receipt,plan,output,audit=not offline)
    now = int(time.time())
    body = dict(type=gov.REQUEST,id=uuid4().hex,policy=digest(encode(rules)),action=action,
                expected=gov.slot(state),issued=now,expires=now+rules["lifetime"],canary=canary,**evidence)
    envelope = gov.sign(body, private)
    gov.verify_request(envelope,rules)
    gov.check_current(body,state,now)
    dest = root/"governance"/(body["id"]+".zip")
    write(output/"request.sig.json",encode(envelope))
    write(dest, raw)
    gov.submit(root,release.state(root),envelope)
    return body["id"]


def inspect(root, identity):
    state = release.state(root)
    rules = gov.policy(root,state)
    with gov.database(root) as db:
        row = gov.lookup(db,identity)
        body, decision = gov.read_row(row,rules)
    envelope = json.loads(row["request"])
    package = root/"governance"/(identity+".zip")
    manifest, files, _ = release.read_bundle(package,body["sha256"])
    gov.check_sources(body,manifest,files)
    return rules, envelope, decision, package


def review(root, identity, key, choice, note):
    rules, envelope, decision, _ = inspect(root,identity)
    need(decision is None, "A decision already exists.")
    gov.check_current(envelope["payload"],release.state(root),int(time.time()))
    signed = gov.decision_for(envelope,key,rules,choice,note)
    gov.verify_decision(signed,envelope,rules)
    return signed


def apply(root, identity, wheels=None):
    rules, envelope, decision, package = inspect(root,identity)
    body = envelope["payload"]
    need(decision and decision["choice"] == "approve","Missing independent approval.")
    options = dict(approval=identity, expected=body["expected"]["slot"], wheelhouse=wheels,
                   expected_sha=body["expected"]["sha256"], commit=body["commit"])
    if body["action"] == "rollback":
        result = release.switch(root,**options)
    else:
        result = release.switch(root,package,body["sha256"],**options)
    return result["active"]


def rehearse(root, bundle, receipt, plan, canary, output, offline=False):
    # Demonstration signers exist only in memory. No deployed policy trusts these keys.
    cls = gov.crypto()[0].Ed25519PrivateKey
    builder, reviewer = cls.generate(), cls.generate()
    rules = enroll(root,gov.public(builder),gov.public(reviewer),offline)
    identity = propose(root,builder,bundle,receipt,plan,canary,output,offline=offline)
    signed = review(root,identity,reviewer,"approve","Disposable two-key rehearsal")
    gov.record(root,signed,"rehearsal")
    _, envelope, _, package = inspect(root,identity)
    body = envelope["payload"]
    manifest, files, raw = release.read_bundle(package,body["sha256"])
    gov.authorize(root,release.state(root),identity,"deploy",body["sha256"],manifest,files)
    changed = dict(envelope,payload=dict(body,commit="0"*40))
    try:
        gov.verify_request(changed,rules)
    except supply.Refused:
        pass
    else:
        raise supply.Refused("Modified release metadata accepted.")
    damaged = root/"altered.zip"
    damaged.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
    try:
        release.read_bundle(damaged,body["sha256"])
    except release.Refused:
        pass
    else:
        raise supply.Refused("Modified release ZIP accepted.")
    write(output/"test-policy.json",encode(rules))
    write(output/"test.approval.json",encode(signed))
    write(output/"governance.json",encode(gov.summary(root)))
    verify_files(bundle,output,rules,output/"test.approval.json")
    from cyclonedx.validation.json import JsonStrictValidator
    from cyclonedx.schema import SchemaVersion
    need(not JsonStrictValidator(SchemaVersion.V1_6).validate_str((output/"release.cdx.json").read_text("utf8")),
         "CycloneDX schema validation failed.")
    return dict(mode="rehearsal",commit=body["commit"],packages=len(body["packages"]),
                scanned=body["audit"]["scanned"], modified_zip_rejected=True,
                modified_request_rejected=True, deployed=False)


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command",required=True)
    for name in ("keygen","init","request","inspect","review","record","apply","status","rehearse","verify"):
        p = commands.add_parser(name)
        if name not in ("keygen","rehearse","verify"):
            p.add_argument("--root",type=Path,default=DEFAULT)
        if name == "verify":
            for opt in ("bundle","policy","evidence"):
                p.add_argument("--"+opt,type=Path,required=True)
            p.add_argument("--decision",type=Path)
        if name in ("keygen","request","review"):
            p.add_argument("--key",type=Path,required=True)
        if name == "init":
            p.add_argument("--builder",type=Path,required=True)
            p.add_argument("--reviewer",type=Path,required=True)
        if name in ("inspect","review","apply"):
            p.add_argument("--id",required=True)
        if name in ("request","rehearse"):
            for opt in ("bundle","receipt","plan","canary","output"):
                p.add_argument("--"+opt,type=Path,required=True)
        if name in ("init","request","rehearse"):
            p.add_argument("--offline",action="store_true",help="Explicitly allow an unscanned paper rehearsal.")
        if name == "request":
            p.add_argument("--action",choices=("deploy","rollback"),default="deploy")
        if name == "review":
            p.add_argument("--choice",choices=("approve","reject"),required=True)
            p.add_argument("--note",required=True)
            p.add_argument("--out",type=Path,required=True)
        if name == "record":
            p.add_argument("--decision",type=Path,required=True)
        if name == "apply":
            p.add_argument("--wheelhouse",type=Path)
    return cli


def execute(args):
    command = args.command
    if command == "keygen":
        return keygen(args.key)
    if command == "verify":
        return verify_files(args.bundle,args.evidence,gov.read_json(args.policy,2048),args.decision)
    if command in ("request","rehearse"):
        inputs = (args.bundle,gov.read_json(args.receipt),gov.read_json(args.plan,32_000_000),
                  gov.read_json(args.canary,65536),args.output)
        if command == "rehearse":
            with TemporaryDirectory(prefix="edge-review-") as directory:
                return rehearse(Path(directory),*inputs,offline=args.offline)
        return dict(id=propose(args.root.resolve(),unlock(args.key),*inputs,action=args.action,offline=args.offline))
    root = args.root.resolve()
    if command == "init":
        return enroll(root,args.builder.read_text().strip(),args.reviewer.read_text().strip(),args.offline)
    if command == "status":
        return gov.summary(root)
    if command == "inspect":
        return inspect(root,args.id)[1]["payload"]
    if command == "review":
        signed = review(root,args.id,unlock(args.key),args.choice,args.note)
        write(args.out,encode(signed))
        return signed["payload"]
    if command == "record":
        return gov.record(root,gov.read_json(args.decision,4096),"operator-cli")
    if command == "apply":
        return apply(root,args.id,args.wheelhouse)


if __name__ == "__main__":
    cli = parser()
    try:
        print(json.dumps(execute(cli.parse_args()),indent=2))
    except (release.Refused,supply.Refused) as exc:
        cli.exit(1,str(exc)+"\n")
    except (OSError,ValueError,TypeError,ImportError,sqlite3.Error,KeyError,GetPassWarning,
            EOFError,subprocess.SubprocessError,BadZipFile) as exc:
        cli.exit(2,"Cannot verify keys, dependency data, package or review state. Check the release guide.\n")
