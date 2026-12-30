"""Manual GitHub Actions bridge to the dedicated SSM command. No shell input."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate(env):
    action, expected = env["EDGE_OPERATION"], env["EDGE_EXPECTED"]
    require(env["GITHUB_REF"] == "refs/heads/main" and re.fullmatch("[a-f0-9]{40}", env["GITHUB_SHA"]),
            "Only main can deploy.")
    require(action in ("status", "deploy", "rollback"), "Invalid staging action.")
    require(re.fullmatch("empty|[a-f0-9]{32}", expected) and not (action == "rollback" and expected == "empty"),
            "Use the current slot from the staging report.")
    instance = env["EDGE_AWS_INSTANCE"]
    require(re.fullmatch("i-[0-9a-f]{17}", instance) and env["EDGE_AWS_DOCUMENT"] == "EdgeDesk-" + instance
            and re.fullmatch("edge-paper-releases-[a-z0-9-]{1,42}", env["EDGE_AWS_BUCKET"]),
            "Check the staging environment against the Terraform outputs.")
    if action == "deploy":
        require(re.fullmatch("[1-9][0-9]{0,19}", env["EDGE_RUN_ID"]), "A numeric CI run ID is required.")


def check_run(env):
    validate(env)
    if env["EDGE_OPERATION"] != "deploy":
        return
    url = f'repos/{env["GITHUB_REPOSITORY"]}/actions/runs/{env["EDGE_RUN_ID"]}'
    run = json.loads(subprocess.check_output(["gh", "api", url], timeout=60))
    require(run["head_sha"] == env["GITHUB_SHA"] and run["head_branch"] == "main"
            and run["event"] == "push" and run["path"] == ".github/workflows/tests.yml"
            and run["status"] == "completed" and run["conclusion"] == "success",
            "Use a successful Offline checks push run for this exact main commit.")


def aws(*args):
    result = subprocess.run(["aws", *args, "--output", "json", "--no-cli-pager"],
                            capture_output=True, timeout=90)
    if result.returncode:
        if args[1] == "get-command-invocation" and b"InvocationDoesNotExist" in result.stderr:
            return {"Status": "Pending"}
        raise RuntimeError("AWS request failed during " + args[1] + ". Inspect the workflow and SSM.")
    return json.loads(result.stdout)


def dispatch(env, directory):
    validate(env)
    action, expected = env["EDGE_OPERATION"], env["EDGE_EXPECTED"]
    commit = digest = "none"
    if action == "deploy":
        package = directory/"artifact"/"edge.zip"
        receipt = json.loads((package.parent/"release.json").read_bytes())
        commit = env["GITHUB_SHA"]
        require(package.stat().st_size <= 32 * 1024 * 1024, "Package too large.")
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        require(receipt["commit"] == commit and receipt["sha256"] == digest, "CI artifact mismatch.")
        aws("s3api", "put-object", "--bucket", env["EDGE_AWS_BUCKET"], "--body", str(package),
            "--key", "packages/" + digest + ".zip")
    params = dict(Action=[action], Expected=[expected], Digest=[digest], Commit=[commit])
    instance = env["EDGE_AWS_INSTANCE"]
    command = aws("ssm", "send-command", "--document-name", env["EDGE_AWS_DOCUMENT"],
                  "--instance-ids", instance, "--parameters", json.dumps(params),
                  "--timeout-seconds", "120")["Command"]["CommandId"]
    print("SSM command", command, flush=True)
    deadline = time.monotonic() + 1680
    while time.monotonic() < deadline:
        result = aws("ssm", "get-command-invocation", "--command-id", command, "--instance-id", instance)
        if result["Status"] in ("Pending", "InProgress", "Delayed"):
            time.sleep(5)
            continue
        require(result["Status"] == "Success", "SSM operation failed. Check status before retrying.")
        report = json.loads(result["StandardOutputContent"])
        require(report["format"] == "edge-deployments-1", "Invalid status report.")
        active = report["active"]
        if action == "deploy":
            require(active and active["sha256"] == digest and active["commit"] == commit, "Wrong release selected.")
        elif action == "rollback":
            require(active and active["slot"] != expected and report["previous"]["slot"] == expected,
                    "Rollback was not confirmed.")
        if active:
            require(re.fullmatch("[a-f0-9]{32}", active["slot"]), "Invalid slot.")
        print("Selected slot", active["slot"] if active else "empty")
        with (directory/"staging.release.json").open("x", encoding="utf8") as stream:
            json.dump(report, stream, indent=2)
        return
    raise TimeoutError("SSM status unknown. Inspect the host before retrying.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["check", "apply"])
    if parser.parse_args().step == "check":
        check_run(os.environ)
    else:
        dispatch(os.environ, Path.cwd())
