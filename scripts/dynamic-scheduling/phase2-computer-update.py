#!/usr/bin/env python3
"""Install an already built official Computer release into the isolated enrollment.

The native installer verifies archive manifests and refuses active Operations.
It preserves the existing Computer identity, workspace, profile, and sessions.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inspect", "install"])
    parser.add_argument("--release", type=Path, default=Path(".linger-runtime/phase2/computer-release-next"))
    args = parser.parse_args()
    os.umask(0o077)
    repo = Path(__file__).resolve().parents[2]
    root = repo / ".linger-runtime/phase2/computer"
    release = args.release.resolve()
    manifest = json.loads((release / "release.json").read_text())
    target = manifest["targets"]["linux-x64"]
    config = root / "installation/config.json"
    before = json.loads(config.read_text())
    checked = {}
    for kind in ["app", "deps"]:
        entry = target[kind]
        archive = release / "files" / entry["file"]
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if digest != entry["sha256"] or archive.stat().st_size != entry["size"]:
            raise ValueError(f"{kind} archive differs from the official release manifest")
        checked[kind] = {"sha256": digest, "size": entry["size"], "file": entry["file"]}
    if args.action == "inspect":
        print(json.dumps({"version": manifest["version"], "archives": checked, "installed": False}, indent=2))
        return
    env = json.loads((root / "environment.json").read_text())
    account = json.loads((repo / ".linger-runtime/phase2/stack/account.json").read_text())
    env.update({"LINGER_WEB_URL": account["base_url"],
        "LINGER_COMPUTER_DATA_DIR": str(config.parent),
        "LINGER_COMPUTER_CONFIG": str(config),
        "LINGER_COMPUTER_BIN_DIR": str(root / "bin"),
        "LINGER_COMPUTER_APP_ARCHIVE": str(release / "files" / target["app"]["file"]),
        "LINGER_COMPUTER_APP_SHA256": target["app"]["sha256"],
        "LINGER_COMPUTER_DEPS_ARCHIVE": str(release / "files" / target["deps"]["file"]),
        "LINGER_COMPUTER_DEPS_SHA256": target["deps"]["sha256"],
        "LINGER_COMPUTER_DEPS_SIZE": str(target["deps"]["size"]),
    })
    with (root / "native-install.log").open("w") as log:
        subprocess.run(["bash", str(repo / "scripts/install-linger-computer.sh")], env=env,
                       cwd=repo, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)
    after = json.loads(config.read_text())
    if before != after:
        raise AssertionError("Native upgrade changed the existing enrollment configuration; inspect before proceeding")
    evidence = {"version": manifest["version"], "archives": checked, "installed": True,
                "computer_id": after["runner_id"], "configuration_preserved": True}
    output = repo / "docs/dynamic-scheduling/results/phase2/computer-upgrade.json"
    output.write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
