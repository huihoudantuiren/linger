#!/usr/bin/env python3
"""Enroll and inspect a genuine isolated Computer using public PKCE enrollment.

The API authorizes enrollment and the bundled CLI exchanges the one-time token.
No Computer readiness, heartbeat, model catalog, or product state is fabricated.
"""
import argparse
import base64
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import subprocess
import urllib.request


def computer_temp_root(root, requested=None):
    environment_file = root / "environment.json"
    recorded = json.loads(environment_file.read_text()) if environment_file.exists() else {}
    selected = requested or Path(recorded.get("TMPDIR", root / "tmp"))
    if selected.is_symlink():
        raise ValueError("Computer temporary root must not be a symlink")
    selected = selected.resolve()
    selected.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = selected.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o777 != 0o700:
        raise ValueError("Computer temporary root must be owned by this user with mode0700")
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["enroll", "status", "live", "restart"])
    parser.add_argument("--account", type=Path, default=Path(".linger-runtime/phase2/stack/account.json"))
    parser.add_argument("--model-url", default="http://127.0.0.1:28031/v1")
    parser.add_argument("--temp-root", type=Path, help="Private temporary root; later commands retain the saved selection")
    args = parser.parse_args()
    os.umask(0o077)
    repo = Path(__file__).resolve().parents[2]
    root = repo / ".linger-runtime/phase2/computer"
    bundle = repo / "apps/computer/dist/bundle"
    active_bundle = root / "installation/active-bundle"
    if active_bundle.exists():
        name = active_bundle.read_text().strip()
        if not name.startswith("lib-") or Path(name).name != name:
            raise ValueError("Invalid native installer active-bundle metadata")
        bundle = active_bundle.parent / name
    cli = bundle / "cli/linger-computer"
    config = root / "installation/config.json"
    evidence = repo / "docs/dynamic-scheduling/results/phase2"
    evidence.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    temp_root = computer_temp_root(root, args.temp_root)
    for directory in [root / "home", root / "pi", root / "tmp", config.parent]:
        directory.mkdir(parents=True, exist_ok=True)
    env = {key: os.environ[key] for key in ["PATH", "LANG", "SHELL"] if key in os.environ}
    # Child-process home is separate so native Runtime discovery cannot read
    # another Computer's providers, credentials, skills, or sessions.
    env.update({"HOME": str(root / "home"), "PI_CODING_AGENT_DIR": str(root / "pi"),
                "TMPDIR": str(temp_root), "NO_PROXY": "127.0.0.1,localhost"})
    (root / "environment.json").write_text(json.dumps(env, indent=2))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    account = json.loads(args.account.read_text())

    def request(method, path, body=None):
        req = urllib.request.Request(account["base_url"] + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=30) as response:
            return json.load(response)

    def command(arguments, input_text=None):
        result = subprocess.run([str(cli), *arguments, "--config", str(config)],
            input=input_text, text=True, env=env, cwd=repo, capture_output=True, timeout=150)
        name = "-".join(arguments[:2])
        (root / (name + ".log")).write_text(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(f"Computer {name} failed ({result.returncode}); inspect private log.")
        return result.stdout

    request("POST", "/v0/auth/login", {"identifier": account["identifier"], "password": account["password"]})
    if args.action == "enroll":
        if config.exists():
            raise SystemExit("Existing enrollment retained; use status or restart.")
        with opener.open(args.model_url.rstrip("/") + "/models", timeout=15) as response:
            model = json.load(response)["data"][0]["id"]
        (root / "pi/models.json").write_text(json.dumps({"providers": {"phase2-local": {
            "baseUrl": args.model_url, "api": "openai-completions", "apiKey": "local-no-auth",
            "models": [{"id": model, "name": "Existing local Qwen (serial measured API)",
                "reasoning": False, "input": ["text"], "contextWindow": 32768, "maxTokens": 1024,
                "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}}]}}}, indent=2))
        (root / "pi/settings.json").write_text(json.dumps({"defaultProvider": "phase2-local", "defaultModel": model,
            "defaultThinkingLevel": "off", "compaction": {"enabled": False}, "retry": {"enabled": False}, "cacheWarming": "off"}, indent=2))
        verifier = secrets.token_urlsafe(32)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        display_name = "Phase 2 isolated local Qwen Computer"
        authorization = request("POST", f'/v0/tenants/{account["tenant_id"]}/local-computer-enrollments',
            {"display_name": display_name, "redirect_uri": "http://127.0.0.1:9/callback", "code_challenge": challenge})
        token = {**authorization, "origin": account["base_url"], "display_name": display_name,
                 "tenant_id": account["tenant_id"], "code_verifier": verifier}
        encoded = "linger-connect-v1." + base64.urlsafe_b64encode(json.dumps(token).encode()).decode().rstrip("=")
        # Retain private token until expiry to permit the CLI's same-token retry.
        (root / "enrollment-token.txt").write_text(encoded)
        command(["login", "--token-stdin", "--enabled-runtime", "pi", "--pi-path", str(bundle / "cli/computer-tools/bin/pi")], encoded + "\n")
    elif args.action == "restart":
        command(["daemon", "restart"])
    if args.action == "live":
        report = json.loads(command(["runtime", "check", "pi", "--live", "--json"]))
        (evidence / "computer-live-runtime.json").write_text(json.dumps(report, indent=2) + "\n")
    else:
        report = {"daemon": json.loads(command(["daemon", "status", "--json"])),
                  "doctor": json.loads(command(["doctor", "--json"])),
                  "computers": request("GET", f'/v0/tenants/{account["tenant_id"]}/local-computers')}
        (evidence / "computer-readiness.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
