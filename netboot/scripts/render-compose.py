#!/usr/bin/env python3
"""Render docker-compose.truenas.yml into a literal YAML for the TrueNAS "Install via YAML" dialog.

TrueNAS does not read .env files or resolve relative bind paths, so this script:
  * substitutes ${VAR} and ${VAR:-default} from .env (and the environment),
  * turns every ./path into an absolute path under REFURB_ROOT (default: the repo folder),
  * drops the dnsmasq "pxe" service unless PXE_MODE=dnsmasq.

Usage:  python3 netboot/scripts/render-compose.py > refurb-truenas.yml
"""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "docker-compose.truenas.yml"


def load_env() -> dict:
    env = dict(os.environ)
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip())
    env.setdefault("HTTP_PORT", "8088")
    env.setdefault("HTTPS_PORT", "8443")
    env.setdefault("PXE_MODE", "netbootxyz")
    return env


def substitute(text: str, env: dict) -> str:
    pattern = re.compile(r"\$\{(\w+)(?::-([^{}]*))?\}")  # innermost first: defaults may nest ${...}

    def repl(m):
        name, default = m.group(1), m.group(2)
        return env.get(name, default if default is not None else "")

    # nested defaults such as ${BASE_URL:-http://${SERVER_IP:-x}:8000} need two passes
    for _ in range(5):
        new = pattern.sub(repl, text)
        if new == text:
            break
        text = new
    return text


def main() -> int:
    env = load_env()
    if not env.get("SERVER_IP"):
        print("SERVER_IP is not set: create .env from .env.example first", file=sys.stderr)
        return 1
    root = env.get("REFURB_ROOT", str(ROOT)).rstrip("/")
    text = SRC.read_text()
    if env["PXE_MODE"] != "dnsmasq":
        text = re.sub(r"\n  # --- pxe begin.*?# --- pxe end\n", "\n", text, flags=re.S)
    text = substitute(text, env)
    text = re.sub(r"(?m)^(\s+- )\./", lambda m: m.group(1) + root + "/", text)  # bind mounts
    text = text.replace("$$", "$")                                   # compose escaping not needed in plain YAML
    header = (f"# Rendered by netboot/scripts/render-compose.py for SERVER_IP={env['SERVER_IP']} "
              f"HTTP_PORT={env['HTTP_PORT']} ROOT={root} PXE_MODE={env['PXE_MODE']}\n")
    sys.stdout.write(header + text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
