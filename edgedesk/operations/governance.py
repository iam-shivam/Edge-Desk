"""Pinned release trust, signed decisions and an atomic, single-decision review queue."""
from contextlib import closing, contextmanager
import json
import platform
import re
import sqlite3
import sys
import time
from uuid import uuid4

from edgedesk.operations import canary
from edgedesk.operations.supply import Refused, digest, encode, lockfile, need, sbom

REQUEST = "edge-release-request-1"
REVIEW = "edge-release-review-1"
FORMAT = "edge-governance-1"
HEX = re.compile("[a-f0-9]{64}")
ID = re.compile("[a-f0-9]{32}")


def crypto():
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519
        from cryptography.exceptions import InvalidSignature
        return ed25519, InvalidSignature
    except ImportError as exc:
        raise Refused("Install the release signing dependencies.") from exc


def public(key):
    from cryptography.hazmat.primitives import serialization as ser
    return key.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw).hex()


def fingerprint(value):
    return digest(bytes.fromhex(value))


def sign(data, private):
    return dict(payload=data, signature=private.sign(encode(data)).hex())


def verified(envelope, key, kind):
    lib, invalid = crypto()
    need(set(envelope) == {"payload","signature"} and re.fullmatch("[a-f0-9]{128}", envelope["signature"]),
         "Invalid signature envelope.")
    body = envelope["payload"]
    need(body["type"] == kind, "Wrong signature purpose.")
    try:
        lib.Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(
            bytes.fromhex(envelope["signature"]), encode(body))
    except (invalid, ValueError) as exc:
        raise Refused("Untrusted signature or modified evidence.") from exc
    return body


def policy_for(builder, reviewer, *, offline=False):
    need(HEX.fullmatch(builder) and HEX.fullmatch(reviewer) and builder != reviewer,
         "Use distinct builder and reviewer public keys.")
    return dict(id=uuid4().hex, environment="paper-staging", builder=builder, reviewer=reviewer,
                require_scan=not offline, lifetime=86400)


def configured(root, state):
    return "governance" in state or (root/"governance").exists()


def read_json(path, limit=2_000_000):
    need(not path.is_symlink() and path.is_file() and path.stat().st_size <= limit, "Missing or unsafe evidence.")
    return json.loads(path.read_bytes())


def policy(root, state):
    home = root/"governance"
    need(not home.is_symlink(), "Linked trust directory.")
    result = read_json(home/"policy.json", 2048)
    need(state.get("governance") == digest(encode(result)) and result["builder"] != result["reviewer"]
         and ID.fullmatch(result["id"]) and result["environment"] == "paper-staging",
         "Missing or changed trust policy.")
    return result


def initialize(root, rules, state, save):
    need(not configured(root, state) and not state["active"] and not state["previous"],
         "Enroll an empty staging root. Existing trust cannot be replaced.")
    home = root/"governance"
    home.mkdir(mode=0o700)
    save(home/"policy.json", rules)
    with closing(sqlite3.connect(home/"reviews.sqlite3")) as db:
        db.execute("""CREATE TABLE reviews(
            id TEXT PRIMARY KEY, request BLOB NOT NULL, decision BLOB, actor TEXT,
            submitted INTEGER NOT NULL, recorded INTEGER,
            CHECK((decision IS NULL) = (recorded IS NULL)))""")
    state["governance"] = digest(encode(rules))
    save(root/"status.json", state)


@contextmanager
def database(root, write=False):
    path = root/"governance"/"reviews.sqlite3"
    need(path.is_file() and not path.is_symlink(), "Review database missing.")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode="+("rw" if write else "ro"),
                                 timeout=10, uri=True)) as db:
        db.row_factory = sqlite3.Row
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db


def slot(state):
    active = state["active"]
    return dict(slot=active["slot"], sha256=active["sha256"]) if active else dict(slot="empty", sha256=None)


def verify_request(envelope, rules):
    need(HEX.fullmatch(rules["builder"]) and HEX.fullmatch(rules["reviewer"])
         and rules["builder"] != rules["reviewer"] and rules["environment"] == "paper-staging"
         and type(rules["require_scan"]) is bool and rules["lifetime"] == 86400, "Invalid trust policy.")
    body = verified(envelope, rules["builder"], REQUEST)
    need(body["policy"] == digest(encode(rules)) and ID.fullmatch(body["id"])
         and body["action"] in ("deploy","rollback") and HEX.fullmatch(body["sha256"])
         and re.fullmatch("[a-f0-9]{40}",body["commit"]) and body["expires"]-body["issued"] == rules["lifetime"],
         "Invalid request binding.")
    proof = canary.validate(body["canary"])
    need(proof["decision"] == "PROMOTE" and proof["candidate"] == {
        "sha256":body["sha256"], "commit":body["commit"]}, "Canary did not approve this exact candidate.")
    audit = body["audit"]
    need(not audit["findings"] and ((audit["scanned"] is True and audit["covered"] == len(body["packages"]))
         or (not rules["require_scan"] and audit == dict(scanned=False, covered=0, findings=[]))),
         "A complete, clean dependency scan is required.")
    return body


def check_sources(body, manifest, files):
    need(body["commit"] == manifest["commit"] and body["version"] == manifest["version"]
         and body["files"] == len(files),
         "Package revision differs from signed request.")
    requirements = lockfile(body["packages"], files["requirements.txt"])
    inventory = sbom(body["commit"], body["sha256"], body["packages"], manifest["files"])
    need(digest(requirements) == body["lock"] and digest(encode(inventory)) == body["sbom"],
         "Dependency lock or SBOM mismatch.")
    return requirements


def check_current(body, state, now):
    need(body["issued"] <= now < body["expires"], "Review window closed.")
    need(body["expected"] == slot(state), "Release slot changed. Submit a new request.")
    need(body["sha256"] != slot(state)["sha256"], "Already active.")
    if body["action"] == "rollback":
        previous = state["previous"]
        need(previous and previous["sha256"] == body["sha256"], "Wrong rollback target.")


def submit(root, state, envelope):
    rules = policy(root,state)
    body = verify_request(envelope,rules)
    now = int(time.time())
    check_current(body,state,now)
    with database(root, True) as db:
        db.execute("INSERT INTO reviews(id,request,submitted) VALUES (?,?,?)",
                   (body["id"], encode(envelope), now))


def lookup(db, identity):
    need(ID.fullmatch(identity), "Invalid review ID.")
    row = db.execute("SELECT * FROM reviews WHERE id=?", (identity,)).fetchone()
    need(row, "Unknown review ID.")
    return row


def decision_for(envelope, reviewer, rules, choice, note):
    body = verify_request(envelope,rules)
    need(public(reviewer) == rules["reviewer"], "Use the independent reviewer key.")
    return sign(dict(type=REVIEW, request=body["id"], evidence=digest(encode(envelope)),
                     choice=choice, note=note, decided=int(time.time())), reviewer)


def verify_decision(signed, envelope, rules):
    decision = verified(signed,rules["reviewer"],REVIEW)
    body = envelope["payload"]
    need(set(decision) == {"type","request","evidence","choice","note","decided"} and
         decision["request"] == body["id"] and decision["evidence"] == digest(encode(envelope))
         and decision["choice"] in ("approve","reject") and type(decision["decided"]) is int
         and body["issued"] <= decision["decided"] < body["expires"]
         and isinstance(decision["note"],str) and 4 <= len(decision["note"].strip()) <= 240
         and decision["note"].isprintable(), "Invalid or unrelated signed review.")
    return decision


def record(root, signed, actor):
    """A byte-equivalent retry returns the recorded decision. A second verdict is refused."""
    with database(root, True) as db:
        state = read_json(root/"status.json")
        rules = policy(root,state)
        row = lookup(db,signed["payload"]["request"])
        request = json.loads(row["request"])
        body = verify_request(request,rules)
        decision = verify_decision(signed,request,rules)
        need(body["id"] == row["id"],"Request mismatch.")
        if row["decision"] is not None:
            need(row["decision"] == encode(signed), "Decision is final.")
            return dict(id=row["id"], replayed=True, choice=decision["choice"])
        now = int(time.time())
        check_current(body,state,now)
        need(decision["decided"] <= now, "Review timestamp is in the future.")
        db.execute("UPDATE reviews SET decision=?,actor=?,recorded=? WHERE id=? AND decision IS NULL",
                   (encode(signed), actor, now, row["id"]))
        return dict(id=row["id"], replayed=False, choice=decision["choice"])


def read_row(row, rules):
    envelope = json.loads(row["request"])
    body = verify_request(envelope,rules)
    need(row["id"] == body["id"], "Request identity mismatch.")
    decision = verify_decision(json.loads(row["decision"]),envelope,rules) if row["decision"] else None
    return body, decision


def authorize(root, state, identity, action, sha, manifest, files, *, serving=False):
    rules = policy(root,state)
    need(identity and ID.fullmatch(identity), "Use a signed deployment approval.")
    with database(root) as db:
        body, approval = read_row(lookup(db,identity),rules)
    need(approval and approval["choice"] == "approve" and body["sha256"] == sha
         and body["action"] == action, "Approval missing or out of scope.")
    if not serving:
        check_current(body,state,int(time.time()))
        target = dict(implementation_name=sys.implementation.name, python_version=f"{sys.version_info[0]}.{sys.version_info[1]}",
                      sys_platform=sys.platform, platform_machine=platform.machine())
        need(target == body["target"], "Resolve the wheels for this host and Python version.")
    return check_sources(body,manifest,files)


def summary(root):
    if not (root/"status.json").exists() and not (root/"governance").exists():
        return dict(configured=False)
    state = read_json(root/"status.json")
    if not configured(root,state):
        return dict(configured=False)
    rules = policy(root,state)
    now = int(time.time())
    items = []
    with database(root) as db:
        for row in db.execute("SELECT * FROM reviews ORDER BY rowid DESC LIMIT 20"):
            body, decision = read_row(row,rules)
            selected = state["active"] or {}
            status = "pending"
            if selected.get("approval") == row["id"]:
                status = "active"
            elif decision and decision["choice"] == "reject":
                status = "rejected"
            elif body["expected"] != slot(state):
                status = "stale"
            elif now >= body["expires"] or now < body["issued"]:
                status = "expired"
            elif decision:
                status = "approved"
            items.append(dict(id=row["id"], status=status, action=body["action"], sha256=body["sha256"],
                              version=body["version"], commit=body["commit"], expected=body["expected"]["slot"],
                              sbom=body["sbom"], lock=body["lock"], evidence=digest(row["request"]),
                              packages=body["packages"], files=body["files"], scanned=body["audit"]["scanned"],
                              issued=body["issued"],expires=body["expires"], decision=decision,
                              actor=row["actor"], canary=body["canary"]["decision"]))
    return dict(configured=True, format=FORMAT, environment=rules["environment"], require_scan=rules["require_scan"],
                policy=digest(encode(rules)), builder=fingerprint(rules["builder"]),
                reviewer=fingerprint(rules["reviewer"]), items=items)
