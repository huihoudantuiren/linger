#!/usr/bin/env python3
"""Exercise real TeamHub scheduling HTTP APIs against an owned test instance.

The private JSON config must contain base_url, identifier, password, task_id,
and fixture_description. Credentials and cookies are never written to evidence.
"""
import argparse
import http.cookiejar
import json
import pathlib
import urllib.error
import urllib.request
import uuid


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    config = json.loads(pathlib.Path(args.config).read_text())
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    base = config["base_url"].rstrip("/")
    evidence = {"kind": "real_teamhub_http", "fixture": config["fixture_description"], "checks": []}

    def request(method, path, body=None, key=None, client=opener):
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method=method)
        try:
            response = client.open(req, timeout=30)
        except urllib.error.HTTPError as error:
            response = error
        payload = response.read()
        return response.status, response.headers, json.loads(payload) if payload else None

    def check(condition, name):
        evidence["checks"].append({"name": name, "passed": bool(condition)})
        if not condition:
            raise AssertionError(name)

    try:
        status, _, _ = request("POST", "/v0/auth/login", {"identifier": config["identifier"], "password": config["password"]})
        check(status == 200, "authenticated login")
        task_id = config["task_id"]
        path = f"/v0/work-items/{task_id}"
        status, _, item = request("GET", path)
        check(status == 200 and item["kind"] == "task", "read existing fixture Task")
        payload = {"expected_version": item["version"], "scheduling": {"base_priority": 20, "override_priority": 95, "deadline": "2026-11-28T18:00:00+08:00", "reason": "Submission moved earlier"}}
        key = str(uuid.uuid4())
        status, _, updated = request("PATCH", path, payload, key)
        check(status == 200 and updated["id"] == task_id and updated["scheduling"]["override_priority"] == 95, "promote existing identity")
        status, headers, replay = request("PATCH", path, payload, key)
        check(status == 200 and headers.get("Idempotent-Replay") == "true" and replay == updated, "idempotent replay")
        status, _, read = request("GET", path)
        check(status == 200 and len(read["scheduling_history"]) == 1 and read["scheduling"] == updated["scheduling"], "fresh read and one committed audit event")
        status, _, _ = request("PATCH", path, payload, str(uuid.uuid4()))
        check(status == 409, "stale version rejected")
        status, _, lower = request("PATCH", path, {"expected_version": updated["version"], "scheduling": {"base_priority": 10, "reason": "No longer urgent"}}, str(uuid.uuid4()))
        check(status == 200 and lower["scheduling"]["base_priority"] == 10 and "deadline" not in lower["scheduling"] and "override_priority" not in lower["scheduling"], "lower priority and clear deadline and override")
        check(len(lower["scheduling_history"]) == 2 and lower["scheduling_history"][0]["old"]["override_priority"] == 95, "old and new policy audit")
        status, _, _ = request("PATCH", path, {"expected_version": lower["version"], "scheduling": {"base_priority": 101, "reason": "Invalid score"}}, str(uuid.uuid4()))
        check(status == 400, "out-of-range priority rejected")
        status, _, _ = request("GET", path, client=urllib.request.build_opener())
        check(status == 401, "unauthenticated read rejected")
        evidence["task_id"] = task_id
        evidence["status"] = "passed"
    except Exception as error:
        evidence["status"] = "failed"
        evidence["error_type"] = type(error).__name__
        raise
    finally:
        pathlib.Path(args.output).write_text(json.dumps(evidence, indent=2) + "\n")


if __name__ == "__main__":
    main()
