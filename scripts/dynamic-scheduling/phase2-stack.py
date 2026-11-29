#!/usr/bin/env python3
"""Start the real Phase 2 app stack against an already fully migrated owned DB.

Uses the supported create-owner operator command, never seeds product records.
All private configuration stays in the ignored runtime directory.
"""
import argparse
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-env", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    repo = Path(__file__).resolve().parents[2]
    root = repo / ".linger-runtime/phase2/stack"
    root.mkdir(parents=True, exist_ok=True)
    if (root / "state.json").exists():
        raise SystemExit("Retained stack exists; inspect its recorded processes before restarting.")
    for port in [28180, 24419, 24421, 23100]:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    env = json.loads(args.database_env.read_text())
    env.update({
        "TEAMHUB_HTTP_ADDRESS": "127.0.0.1:28180",
        "TEAMHUB_BASE_URL": "http://127.0.0.1:28180",
        "TEAMHUB_NODE_SERVICES_URL": "http://127.0.0.1:24419",
        "TEAMHUB_DOCUMENT_RUNTIME_URL": "http://127.0.0.1:24421",
        "NODE_SERVICES_HTTP_ADDRESS": "127.0.0.1:24419",
        "DOCUMENT_RUNTIME_HTTP_ADDRESS": "127.0.0.1:24421",
        "NODE_SERVICES_ROLES": "agent,document",
        "AGENT_DYNAMIC_SCHEDULING_ENABLED": "true",
        "AGENT_DYNAMIC_SCHEDULING_MAX_CONCURRENCY": "1",
        "AGENT_RUNNER_PUBLIC_GATEWAY_URL": "ws://127.0.0.1:24419/v1/runner-gateway",
        "TEAMHUB_CLI_BASE_URL": "http://127.0.0.1:28180",
        "WEB_PUBLIC_ORIGIN": "http://127.0.0.1:23100",
        "PORT": "23100",
        "AGENT_HOME": str(root / "agent"),
        "TEAMHUB_ARTIFACT_STORAGE_ROOT": str(root / "artifacts"),
        "NO_PROXY": "127.0.0.1,localhost",
    })
    env["PATH"] = os.environ["PATH"]
    (root / "environment.json").write_text(json.dumps(env, indent=2))
    account = {"base_url": env["TEAMHUB_BASE_URL"], "web_url": env["WEB_PUBLIC_ORIGIN"],
               "identifier": "phase2-owner@example.test", "password": secrets.token_urlsafe(24)}
    (root / "account.json").write_text(json.dumps(account, indent=2))
    binary = repo / ".linger-runtime/phase2/computer"
    with (root / "owner.log").open("w") as log:
        subprocess.run([str(binary / "account"), "create-owner", "--email", account["identifier"], "--password-stdin"],
                       input=account["password"] + "\n", text=True, env=env, cwd=repo / "apps/teamhub",
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    state = {"processes": {}, "urls": {"teamhub": env["TEAMHUB_BASE_URL"],
             "agent": env["TEAMHUB_NODE_SERVICES_URL"], "document": env["TEAMHUB_DOCUMENT_RUNTIME_URL"],
             "web": env["WEB_PUBLIC_ORIGIN"]}}
    for name, command, cwd in [
        ("teamhub", [str(binary / "teamhub")], repo / "apps/teamhub"),
        ("node-services", ["node", "--import", "tsx", "src/main.ts"], repo / "apps/node-services"),
        ("web", ["pnpm", "exec", "vite", "--host", "127.0.0.1", "--port", "23100", "--strictPort"], repo / "apps/web"),
    ]:
        with (root / (name + ".log")).open("w") as log:
            process = subprocess.Popen(command, env=env, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        state["processes"][name] = process.pid
        (root / "state.json").write_text(json.dumps(state, indent=2))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    for attempt in range(90):
        try:
            for base in state["urls"].values():
                with opener.open(base + "/healthz", timeout=2) as response:
                    assert response.status == 200
            break
        except Exception:
            time.sleep(1)
    else:
        raise SystemExit("One or more services did not become healthy; inspect retained logs.")
    request = urllib.request.Request(account["base_url"] + "/v0/auth/login", data=json.dumps({
        "identifier": account["identifier"], "password": account["password"]}).encode(), headers={"Content-Type": "application/json"})
    with opener.open(request, timeout=30) as response:
        assert response.status == 200
    with opener.open(account["base_url"] + "/v0/tenants", timeout=30) as response:
        tenants = json.load(response)
    account["tenant_id"] = tenants["items"][0]["id"]
    (root / "account.json").write_text(json.dumps(account, indent=2))
    print(json.dumps({"status": "healthy_and_authenticated", **state, "tenant_id": account["tenant_id"]}, indent=2))


if __name__ == "__main__":
    main()
