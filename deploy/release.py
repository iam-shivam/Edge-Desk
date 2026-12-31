"""Manage one loopback paper stage. Enrolled roots also require the signing library."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import time
from uuid import uuid4
from zipfile import ZipFile, ZipInfo, BadZipFile

ROOT = Path(__file__).resolve().parents[1]
FORMAT = "edge-release-1"
REPORT = "edge-deployments-1"
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}")
DIGEST = re.compile("[a-f0-9]{64}")
SLOT = re.compile("[a-f0-9]{32}")
MAX_BYTES = 32 * 1024 * 1024
FILES = re.compile(
    r"(?:requirements\.txt|alembic\.ini|paper_api\.py|terminal\.py|daily_worker\.py|deploy/runner\.py|"
    r"edgedesk/(?:[a-z_]+/)?[a-zA-Z0-9_]+\.py|migrations/(?:env|versions/[a-zA-Z0-9_]+)\.py|"
    r"frontend/(?:js/[a-z0-9_]+\.js|css/[a-z0-9_]+\.css|templates/index\.html))")
REQUIRED = {"deploy/runner.py", "requirements.txt", "alembic.ini", "edgedesk/web/paper_api.py",
            "frontend/templates/index.html", "frontend/js/deployments.js", "migrations/env.py"}


class Refused(Exception):
    """Only fixed, operator-safe explanations are written to the release journal."""


def need(condition, text):
    if not condition:
        raise Refused(text)


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def build(output, version=None, *, revision=None):
    """Only committed runtime paths. Never read untracked files, credentials or operator data."""
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT)

    head = git("rev-parse", "HEAD").decode().strip()
    commit = revision if revision is not None else head
    need(re.fullmatch("[a-f0-9]{40}", commit), "Expected a full Git commit ID.")
    if commit != head:
        need(git("cat-file", "-t", commit).strip() == b"commit", "Expected a Git commit.")
    version = version or commit[:12]
    need(LABEL.fullmatch(version), "Invalid version label.")
    tree = git("ls-tree", "--name-only", "-r", "-z", commit).decode()
    paths = sorted(p for p in tree.split("\0") if FILES.fullmatch(p))
    need(REQUIRED.issubset(paths), "Incomplete application checkout.")
    if commit == head:
        # Include staged additions and deletions that are absent from one of the two trees.
        changed = git("diff", "--no-renames", "--name-only", "-z", commit, "--").decode().split("\0")
        need(not any(FILES.fullmatch(p) for p in changed), "Commit runtime changes before packaging.")
    # Archive from a specific tree, independent of checkout line endings and file timestamps.
    raw_tree = git("-c", "core.autocrlf=false", "-c", "core.eol=lf",
                   "archive", "--format=zip", commit, "--", *paths)
    with ZipFile(BytesIO(raw_tree)) as archive:
        files = {n:archive.read(n) for n in paths}
        need(all(not stat.S_ISLNK(archive.getinfo(n).external_attr >> 16) for n in paths),
             "Linked files cannot be released.")
    manifest = dict(format=FORMAT, commit=commit, version=version,
                    files={name:digest(raw) for name, raw in files.items()})
    payload = BytesIO()
    with ZipFile(payload, "w") as archive:
        for name, raw in [("manifest.json", encode(manifest)), *files.items()]:
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, raw)
    raw = payload.getvalue()
    need(len(raw) <= MAX_BYTES, "Bundle exceeds staging size limit.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as f:
        f.write(raw)
    return dict(commit=commit, version=version, sha256=digest(raw), files=len(files))


def read_bundle(path, expected):
    need(DIGEST.fullmatch(expected) and path.is_file() and not path.is_symlink()
         and path.stat().st_size <= MAX_BYTES, "Invalid bundle or expected SHA-256.")
    raw = path.read_bytes()
    need(digest(raw) == expected, "Artifact digest mismatch.")
    with ZipFile(BytesIO(raw)) as z:
        names = z.namelist()
        need(len(names) <= 1500 and len(names) == len(set(n.lower() for n in names))
             and REQUIRED.union({"manifest.json"}).issubset(names)
             and sum(i.file_size for i in z.infolist()) <= MAX_BYTES, "Invalid release layout.")
        for item in z.infolist():
            need((item.filename == "manifest.json" or FILES.fullmatch(item.filename))
                 and not stat.S_ISLNK(item.external_attr >> 16)
                 and item.filename == item.orig_filename, "Unexpected archive path.")
        manifest = json.loads(z.read("manifest.json"))
        need(manifest["format"] == FORMAT and re.fullmatch("[a-f0-9]{40}", manifest["commit"])
             and LABEL.fullmatch(manifest["version"]), "Unsupported release metadata.")
        files = {n:z.read(n) for n in names if n != "manifest.json"}
        need(manifest["files"] == {k:digest(v) for k,v in files.items()}, "Bundle file mismatch.")
    return manifest, files, raw


def save(path, data):
    temp = path.with_name("." + uuid4().hex + ".tmp")
    with temp.open("xb") as stream:
        stream.write(encode(data))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def state(root):
    path = root / "status.json"
    if not path.exists():
        need(not (root/"slots").exists() or not any((root/"slots").iterdir()),
             "Missing release pointer. Inspect existing slots before continuing.")
        return dict(format=REPORT, active=None, previous=None, history=[])
    data = json.loads(path.read_bytes())
    need(data["format"] == REPORT and isinstance(data["history"], list), "Invalid deployment journal.")
    for entry in (data["active"], data["previous"]):
        if entry:
            need(SLOT.fullmatch(entry["slot"]) and DIGEST.fullmatch(entry["sha256"])
                 and LABEL.fullmatch(entry["version"]), "Invalid release pointer.")
    return data


@contextmanager
def locked(root):
    """Serve, switch and rollback share an OS lock that also releases on a crash."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root/"host.lock").open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Refused("Staging instance busy. Stop the managed service before switching.") from exc
        yield


def connect(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=10)


def financial_state(path):
    """Compare logical financial rows across the switch, including hold state."""
    result = hashlib.sha256()
    with closing(connect(path)) as db:
        db.execute("BEGIN")
        need(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite integrity failed.")
        tables = (("paper_accounts", "account"), ("paper_events", "account, revision"),
                  ("paper_postings", "account, id"), ("posttrade_events", "account, version"),
                  ("recovery_control", "account"), ("recovery_decisions", "account, version"))
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='edge_fix_sessions'").fetchone():
            tables += (("fix_sessions", "account, owner"), ("fix_frames", "account, owner, epoch, ordinal"))
        for table, ordering in tables:
            for row in db.execute(f"SELECT * FROM edge_{table} ORDER BY {ordering}"):
                result.update(encode([table, *row]) + b"\n")
        for row in db.execute("SELECT account,event_id,fingerprint FROM edge_outbox_events ORDER BY sequence"):
            result.update(encode(row)+b"\n")
        version, = db.execute("SELECT version_num FROM edge_paper_version").fetchall()
        need(db.execute("SELECT account FROM edge_paper_accounts").fetchall() == [("demo",)],
             "Only a dedicated demo book may run here.")
    return version[0], result.hexdigest()


def environment():
    # Never inherit a personal book, credentials, feed, scheduled jobs or an external Redis mirror.
    allow = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "TEMP", "TMP", "TMPDIR", "HOME",
             "LANG", "LC_ALL", "COMSPEC", "PATHEXT", "SSL_CERT_FILE")
    return {k:v for k,v in os.environ.items() if k.upper() in allow}


def venv_home(slot):
    home = slot/"venv"
    # Wheel internals can exceed MAX_PATH even when the project path is short.
    # Use the same absolute Windows path for venv creation, pip and the runner.
    if os.name == "nt" and home.is_absolute() and len(home.drive) == 2:
        return Path("\\\\?\\" + str(home))
    return home


def interpreter(slot, isolated):
    if not isolated:
        return Path(sys.executable)
    return venv_home(slot)/("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run_tool(cmd, cwd, timeout, failure):
    try:
        result = subprocess.run(cmd, cwd=cwd, env=environment(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise Refused(failure) from exc
    need(result.returncode == 0, failure)


def provision(slot, dependency_lock=None, wheelhouse=None):
    run_tool([sys.executable, "-I", "-m", "venv", venv_home(slot)], slot, 180, "Virtual environment failed.")
    install = ["-r", "requirements.txt"]
    if dependency_lock is not None:
        pinned = slot/"runtime.lock"
        pinned.write_bytes(dependency_lock)
        install = ["--require-hashes", "--ignore-installed", "-r", str(pinned)]
        if wheelhouse:
            need(wheelhouse.is_dir(), "Missing offline wheel directory.")
            install.extend(["--no-index", "--find-links", wheelhouse.resolve().as_uri()])
    run_tool([interpreter(slot, True), "-I", "-m", "pip", "--isolated", "install",
              "--disable-pip-version-check", "--no-input", "--only-binary=:all:",
              *install], slot/"app", 600, "Dependency installation failed.")


def runner(slot, isolated, command, *args):
    return [str(interpreter(slot, isolated)), "-I", "-B", "-X", "utf8",
            str(slot/"app"/"deploy"/"runner.py"), command, *args]


def probe(slot, isolated):
    run_tool(runner(slot, isolated, "probe"), slot/"app", 240,
             "Candidate startup, migration or financial checks failed.")
    result = json.loads((slot/"probe.json").read_bytes())
    need(result["ok"] is True, "Candidate did not pass the health check.")
    return result


def record(root, current, action, status, item, reason, started):
    line = dict(time=now(), action=action, status=status, version=item.get("version"),
                commit=item.get("commit"), reason=reason, seconds=round(time.monotonic()-started, 3))
    current["history"] = [line, *current["history"][:29]]
    save(root/"status.json", current)


def governed(root, current):
    return "governance" in current or (root/"governance").exists()


def authorize(root, current, identity, action, sha, manifest, files, *, serving=False):
    # The optional standalone AWS bootstrap has no local trust store or application imports.
    if not governed(root, current):
        need(identity is None, "Approval supplied for an unenrolled root.")
        return None
    need(identity and SLOT.fullmatch(identity), "A signed release approval is required.")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        from edgedesk.operations import governance
        return governance.authorize(root, current, identity, action, sha, manifest, files, serving=serving)
    except (ValueError, KeyError, TypeError, OSError, ImportError, sqlite3.Error, RecursionError) as exc:
        raise Refused("Cannot verify approval, trust policy or release evidence.") from exc


def switch(root, bundle=None, sha=None, *, expected=None, isolated=False, commit=None, expected_sha=None,
           approval=None, wheelhouse=None):
    """Validate a private copy first. The only commit point is status.json replacement."""
    root = root.resolve()
    action = "deploy" if bundle is not None else "rollback"
    with locked(root):
        current = state(root)
        if not (root/"status.json").exists():
            save(root/"status.json", current)
        active = current["active"]
        started = time.monotonic()
        info, slot = {}, None
        try:
            if expected is not None:
                need(expected == (active["slot"] if active else "empty"), "Active slot changed. Refresh first.")
            if expected_sha is not None:
                need(active and active["sha256"] == expected_sha, "Baseline package changed. Recheck first.")
            if action == "rollback":
                previous = current["previous"]
                need(active and previous and expected, "Rollback requires a previous release and expected slot.")
                need(previous["schema"] == active["schema"], "Schema mismatch. Manual migration review required.")
                sha = previous["sha256"]
                bundle = root/"packages"/(sha+".zip")
                isolated, commit = previous["isolated"], previous["commit"]
            metadata, files, payload = read_bundle(bundle, sha)
            need(commit is None or metadata["commit"] == commit, "Commit does not match approval.")
            dependency_lock = authorize(root, current, approval, action, sha, metadata, files)
            if dependency_lock is not None:
                isolated = True
            if active and active["sha256"] == sha:
                return current
            info = dict(slot=uuid4().hex, version=metadata["version"], commit=metadata["commit"],
                        sha256=sha, isolated=isolated, activated=now())
            if approval:
                info.update(approval=approval, operation=action)
            packages = root/"packages"
            packages.mkdir(exist_ok=True)
            cache = packages/(sha+".zip")
            if cache.exists():
                need(digest(cache.read_bytes()) == sha, "Cached release failed verification.")
            else:
                with cache.open("xb") as f:
                    f.write(payload)
            slot = root/"slots"/info["slot"]
            app = slot/"app"
            app.mkdir(parents=True)
            for name, raw in files.items():
                dest = app/name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
            if isolated:
                provision(slot, dependency_lock, wheelhouse)
            # Clone the most recent book for both forward and backward deployments.
            # Never rewind financial data to the date of the prior application version.
            book = slot/"paper.sqlite3"
            if active:
                source = root/"slots"/active["slot"]/"paper.sqlite3"
                need(source.is_file() and not source.is_symlink(), "Active paper book missing.")
                with closing(connect(source)) as origin, closing(sqlite3.connect(book)) as replica:
                    origin.backup(replica)
                old_head, before = financial_state(book)
                need(old_head == active["schema"], "Unexpected active schema.")
            checks = probe(slot, isolated)
            head, after = financial_state(book)
            if active:
                need(after == before, "Financial rows changed during release validation.")
                if action == "rollback":
                    need(old_head == head, "Rollback changed schema.")
            info.update(schema=head, revision=checks["revision"], postings=checks["postings"])
            if approval:
                # Provisioning can be slow. Recheck expiry and evidence at the commit point.
                authorize(root, current, approval, action, sha, metadata, files)
                verify_installation(app, files)
            current.update(active=info, previous=active)
            record(root, current, action, "passed", info, "API and ledger verified", started)
        except (Refused, OSError, ValueError, TypeError, KeyError, sqlite3.Error, BadZipFile) as exc:
            message = str(exc) if isinstance(exc, Refused) else "Invalid release, database or staging storage."
            # Re-read the last committed pointer even if saving the new one failed.
            record(root, state(root), action, "failed", info, message, started)
            raise Refused(message) from exc
        return current


def verify_installation(app, files):
    need(not app.is_symlink(), "Linked release directory.")
    for path in app.rglob("*"):
        name = path.relative_to(app).as_posix()
        need(not path.is_symlink(), "Linked file in release directory.")
        if path.is_file() and path.suffix.lower() in (".py", ".pyc", ".pyd", ".so"):
            need(name in files, "Unapproved code in release directory.")
    need(all((app/name).read_bytes() == raw for name,raw in files.items()),
         "Installed application differs from approved package.")


def serve(root, port):
    with locked(root):
        current = state(root)
        active = current["active"]
        need(active and 1024 <= port <= 65535, "Deploy a release and select a valid local port.")
        slot = root/"slots"/active["slot"]
        manifest, files, _ = read_bundle(root/"packages"/(active["sha256"]+".zip"), active["sha256"])
        need(manifest["commit"] == active["commit"], "Commit does not match the selected release.")
        pinned = authorize(root, current, active.get("approval"), active.get("operation"),
                           active["sha256"], manifest, files, serving=True)
        if pinned is not None:
            need(active["isolated"] and (slot/"runtime.lock").read_bytes() == pinned,
                 "Installed dependency lock differs from approval.")
        verify_installation(slot/"app", files)
        need(financial_state(slot/"paper.sqlite3")[0] == active["schema"], "Unexpected database schema.")
        cmd = runner(slot, active["isolated"], "serve", str(port))
        result = subprocess.run(cmd, cwd=slot/"app", env=environment())
        return result.returncode


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    package = commands.add_parser("build")
    package.add_argument("--output", required=True, type=Path)
    package.add_argument("--version")
    package.add_argument("--revision", help="Trusted full Git commit ID. Defaults to HEAD.")
    for name in ("deploy", "rollback", "status", "serve"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--root", type=Path, default=ROOT/"local"/"stage")
        if name == "deploy":
            cmd.add_argument("--bundle", type=Path, required=True)
            cmd.add_argument("--sha256", required=True)
            cmd.add_argument("--commit")
            cmd.add_argument("--isolated", action="store_true", help="Create a new venv and install pinned dependencies.")
            cmd.add_argument("--expected")
        if name == "rollback":
            cmd.add_argument("--expected", required=True, help="Current slot ID from status.")
        if name == "serve":
            cmd.add_argument("--port", type=int, default=8788)
        if name == "status":
            cmd.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "build":
            result = build(args.output, args.version, revision=args.revision)
        else:
            root = args.root.resolve()
            if args.action == "serve":
                return serve(root, args.port)
            if args.action == "status":
                result = state(root)
                if args.output:
                    with args.output.open("xb") as f:
                        f.write(encode(result))
            elif args.action == "deploy":
                result = switch(root, args.bundle, args.sha256, expected=args.expected,
                                isolated=args.isolated, commit=args.commit)
            else:
                result = switch(root, expected=args.expected)
    except (OSError, Refused, ValueError, TypeError, KeyError, BadZipFile, sqlite3.Error,
            subprocess.CalledProcessError) as exc:
        parser.exit(1, (str(exc) if isinstance(exc, Refused) else "Release operation failed. Inspect local state.")+"\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
