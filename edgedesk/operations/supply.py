"""Release evidence for a single Python target. No network calls or key material."""
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit


class Refused(ValueError):
    pass


def need(condition, message):
    if not condition:
        raise Refused(message)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf8")


def digest(raw):
    return sha256(raw).hexdigest()


def identifier(name):
    need(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name),
         "Invalid Python distribution name.")
    return re.sub(r"[-_.]+", "-", name).lower()


def version(value):
    need(isinstance(value, str) and re.fullmatch(r"[0-9][0-9a-zA-Z._+!-]{0,79}", value),
         "Invalid wheel version.")
    return value


def direct_pins(raw):
    pins = {}
    for line in raw.decode("utf8").splitlines():
        item = line.partition("#")[0].strip()
        if not item:
            continue
        match = re.fullmatch(r"([\w.-]+)(\[[\w.,-]+\])?==([^\s]+)", item)
        need(match, "Runtime requirements must be exact pins.")
        name = identifier(match[1])
        need(name not in pins, "Duplicate runtime pin.")
        pins[name] = (version(match[3]), match[2] or "")
    need(pins, "No runtime requirements.")
    return pins


def inventory(plan, requirements):
    """Use only wheel metadata, declared roots and SHA-256 from pip's version 1 report."""
    need(plan["version"] == "1" and 1 <= len(plan["install"]) <= 400, "Invalid installation report.")
    env = plan["environment"]
    target = {k:env[k] for k in ("implementation_name","python_version","sys_platform","platform_machine")}
    need(all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", v) for v in target.values()),
         "Invalid target platform.")
    pins = direct_pins(requirements)
    packages = {}
    for row in plan["install"]:
        name = identifier(row["metadata"]["name"])
        release = version(row["metadata"]["version"])
        download = row["download_info"]
        url = urlsplit(download["url"])
        need(not row.get("is_yanked") and not row.get("is_direct") and url.scheme == "https"
             and url.path.lower().endswith(".whl"), "Only indexed HTTPS wheels are supported.")
        sha = download["archive_info"]["hashes"]["sha256"]
        need(re.fullmatch("[a-f0-9]{64}", sha) and name not in packages, "Invalid or duplicate wheel.")
        need(row["requested"] is (name in pins) and (name not in pins or pins[name][0] == release),
             "Resolved roots differ from the candidate requirements.")
        packages[name] = dict(name=name, version=release, sha256=sha, direct=name in pins)
    need(set(pins) <= packages.keys(), "Missing runtime requirement.")
    return dict(target=target, packages=[packages[k] for k in sorted(packages)])


def lockfile(packages, requirements):
    pins = direct_pins(requirements)
    lines = []
    seen = set()
    for p in packages:
        name, ver = identifier(p["name"]), version(p["version"])
        need(name == p["name"] and name not in seen and p["direct"] is (name in pins) and
             (name not in pins or pins[name][0] == ver) and re.fullmatch("[a-f0-9]{64}", p["sha256"]),
             "Invalid dependency lock.")
        seen.add(name)
        extra = pins.get(name, ("", ""))[1]
        lines.append(f'{name}{extra}=={ver} --hash=sha256:{p["sha256"]}')
    need(set(pins) <= seen, "Incomplete dependency lock.")
    return ("\n".join(lines)+"\n").encode()


def sbom(commit, archive_sha, packages, files):
    """CycloneDX 1.6 flat inventory of the release files and resolved distributions."""
    release_id = "urn:sha256:"+archive_sha

    def hashes(value):
        return [{"alg":"SHA-256", "content":value}]

    app = dict(type="application", name="Edge Desk", version=commit, hashes=hashes(archive_sha),
               **{"bom-ref":release_id})
    components = []
    for package in packages:
        name, ver = package["name"], package["version"]
        purl = "pkg:pypi/"+name+"@"+ver.replace("+", "%2B")
        components.append(dict(type="library", name=name, version=ver, purl=purl,
                               hashes=hashes(package["sha256"]), **{"bom-ref":purl}))
    for name, sha in sorted(files.items()):
        components.append(dict(type="file", name=name, hashes=hashes(sha), **{"bom-ref":"file:"+name}))
    return dict(bomFormat="CycloneDX", specVersion="1.6", version=1,
                metadata={"component":app}, components=components)


def audit_report(report, packages):
    """A missing, skipped or partially scanned distribution cannot count as clean."""
    wanted = {p["name"]:p["version"] for p in packages}
    seen, findings = set(), []
    for item in report["dependencies"]:
        name = identifier(item["name"])
        need(name in wanted and name not in seen and not item.get("skip_reason") and
             item["version"] == wanted[name] and isinstance(item["vulns"], list), "Incomplete dependency audit.")
        seen.add(name)
        for alert in item["vulns"]:
            key = alert["id"]
            need(re.fullmatch(r"[A-Za-z0-9._:-]{1,80}", key), "Invalid advisory ID.")
            findings.append(dict(package=name, advisory=key))
    need(seen == set(wanted), "Audit coverage does not match the release.")
    return dict(scanned=True, covered=len(seen), findings=findings)
