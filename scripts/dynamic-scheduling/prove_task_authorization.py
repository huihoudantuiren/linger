#!/usr/bin/env python3
"""Verify existing Task authorization using two disposable fixture principals."""
import argparse
import http.cookiejar
import json
import pathlib
import subprocess
import urllib.error
import urllib.request
import uuid


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--cookie-file", required=True)
    args = parser.parse_args()
    config = json.loads(pathlib.Path(args.config).read_text())
    base = config["base_url"].rstrip("/")
    owner_jar = http.cookiejar.CookieJar()
    owner = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(owner_jar))
    foreign = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(client, method, path, body=None):
        headers = {"Content-Type": "application/json", "Idempotency-Key": str(uuid.uuid4())}
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
        try:
            response = client.open(req, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        payload = response.read()
        return response.status, json.loads(payload) if payload else None

    checks = []

    def check(value, name):
        checks.append({"name": name, "passed": bool(value)})
        if not value:
            raise AssertionError(name)

    output = {"kind": "real_teamhub_http_authorization", "fixture": config["fixture_description"] + " Test-only second account belongs to a different Tenant; normal deployment remains single-Human.", "checks": checks}
    try:
        code, _ = request(owner, "POST", "/v0/auth/login", {"identifier": config["identifier"], "password": config["password"]})
        check(code == 200, "owner authenticated")
        code, _ = request(foreign, "POST", "/v0/auth/login", {"identifier": "foreign-dynamic@example.test", "password": config["password"]})
        check(code == 200, "different account authenticated")
        path = "/v0/work-items/" + config["task_id"]
        code, before = request(owner, "GET", path)
        check(code == 200, "owner reads existing Task")
        code, _ = request(foreign, "GET", path)
        check(code in (403, 404), "foreign account cannot read Task")
        code, _ = request(foreign, "PATCH", path, {"expected_version": before["version"], "scheduling": {"base_priority": 100, "reason": "Unauthorized fixture request"}})
        check(code in (403, 404), "foreign account cannot update Task")
        code, after = request(owner, "GET", path)
        check(code == 200 and after == before, "denied write leaves Task and audit unchanged")
        cookie = next(cookie.value for cookie in owner_jar if cookie.name == "teamhub_session")
        cookie_path = pathlib.Path(args.cookie_file)
        cookie_path.touch(mode=0o600, exist_ok=True)
        cookie_path.chmod(0o600)
        cookie_path.write_text(cookie)
        command = ["python3", str(pathlib.Path(__file__).with_name("semantic-control.py")), "--teamhub", base, "--tenant", config["tenant_id"], "--cookie-file", str(cookie_path), "--event-id", "explicit-dry-proof", "--task-id", config["task_id"], "--score", "70"]
        dry = subprocess.run(command, capture_output=True, text=True, check=True)
        proposal = json.loads(dry.stdout)
        check(proposal["applied"] is False and proposal["task_id"] == config["task_id"] and proposal["payload"]["scheduling"]["override_priority"] == 70, "semantic CLI explicit dry run reads actual authorized contract")
        code, after_dry = request(owner, "GET", path)
        check(code == 200 and after_dry == before, "dry run does not mutate Task")
        output["dry_run"] = proposal
        output["status"] = "passed"
    except Exception as error:
        output["status"] = "failed"
        output["error_type"] = type(error).__name__
        raise
    finally:
        pathlib.Path(args.output).write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
