#!/usr/bin/env python3
"""Build the Alpine apkovl (overlay tarball) that turns a stock Alpine netboot into the bench agent.

Works on Linux, macOS and Windows (symlinks are written as tar entries, no filesystem symlinks needed).
Reads SERVER_IP and ALPINE_VERSION from ../.env or the environment.
"""
import io
import os
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load_env() -> dict:
    env = dict(os.environ)
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip())
    return env


def main() -> int:
    env = load_env()
    server_ip = env.get("SERVER_IP")
    if not server_ip:
        print("SERVER_IP is not set (put it in .env)", file=sys.stderr)
        return 1
    alpine = env.get("ALPINE_VERSION", "3.21")
    http_port = env.get("HTTP_PORT", "80")
    out = ROOT / "netboot/http/alpine/refurb.apkovl.tar.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    overlay = HERE / "overlay"
    now = int(time.time())

    def add_bytes(tar: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
        info = tarfile.TarInfo(name)
        info.size, info.mode, info.mtime = len(data), mode, now
        tar.addfile(info, io.BytesIO(data))

    def add_symlink(tar: tarfile.TarFile, name: str, target: str) -> None:
        info = tarfile.TarInfo(name)
        info.type, info.linkname, info.mode, info.mtime = tarfile.SYMTYPE, target, 0o777, now
        tar.addfile(info)

    executables = {"etc/local.d/refurb.start", "usr/local/bin/refurb-agent"}
    with tarfile.open(out, "w:gz") as tar:
        for path in sorted(overlay.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(overlay).as_posix()
            if rel == "etc/apk/repositories.template":
                data = path.read_bytes().replace(b"__SERVER_IP__", server_ip.encode()).replace(b"__ALPINE_VERSION__", alpine.encode()).replace(b"__HTTP_PORT__", http_port.encode())
                add_bytes(tar, "etc/apk/repositories", data)
                continue
            add_bytes(tar, rel, path.read_bytes(), 0o755 if rel in executables else 0o644)
        # OpenRC services to start at boot
        # With an apkovl present, Alpine's init does NOT add its default boot services (devfs, modloop, modules,
        # sysctl, bootmisc, syslog ...) unless told to, so list them here. modloop mounts the kernel modules: without
        # it nvme/vmd/tpm/i915 cannot load and the inventory sees neither disks nor TPM.
        for level, svc in (("sysinit", "devfs"), ("sysinit", "dmesg"), ("sysinit", "modloop"),
                           ("sysinit", "udev"), ("sysinit", "udev-trigger"), ("sysinit", "udev-settle"),
                           ("boot", "modules"), ("boot", "sysctl"), ("boot", "hostname"), ("boot", "bootmisc"),
                           ("boot", "syslog"), ("boot", "networking"), ("default", "local")):
            add_symlink(tar, f"etc/runlevels/{level}/{svc}", f"/etc/init.d/{svc}")
        add_bytes(tar, "etc/network/interfaces", b"auto lo\niface lo inet loopback\nauto eth0\niface eth0 inet dhcp\n")
        add_bytes(tar, "etc/hostname", b"refurb\n")
    print(f"built {out.relative_to(ROOT)} ({out.stat().st_size // 1024} KiB) for server {server_ip}:{http_port}, Alpine v{alpine}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
