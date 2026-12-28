"""The agent's drive erase against stand-in nvme/hdparm commands that answer like the real tools, with a file as drive."""
import importlib.util
import os
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

AGENT = Path(__file__).resolve().parents[2] / "agent/overlay/usr/local/bin/refurb-agent"
pytestmark = pytest.mark.skipif(not os.path.exists("/proc/cmdline"), reason="the agent runs on Linux only")

NVME = r'''#!{python}
import os, sys
here, args = {here!r}, sys.argv[1:]
disk, state, mode = here + "/nvme0n1", here + "/state", open(here + "/mode").read()
if args[0] == "id-ctrl":
    print('{{"sanicap": %d, "fna": 0, "mn": "TEST", "fr": "1"}}' % (1 if mode == "crypto" else 2))
elif args[0] == "sanitize":
    if mode == "reject":
        sys.exit("NVMe status: Access Denied")
    size = os.path.getsize(disk)
    if mode != "ignored":
        open(disk, "wb").write(os.urandom(size) if mode == "crypto" else b"\xff" * size if mode == "ones" else bytes(size))
    open(state, "w").write("2")
elif args[0] == "sanitize-log":
    assert "--raw-binary" in args
    n = int(open(state).read())
    sys.stdout.buffer.write((65535 if n == 1 else 30000).to_bytes(2, "little") + (0x100 | n).to_bytes(2, "little") + bytes(508))
    open(state, "w").write("1")
'''

HDPARM = r'''#!{python}
import os, sys
here, args = {here!r}, sys.argv[1:]
disk = here + "/sda"
if args[0] == "-I":
    print("Security: \n\tMaster password revision code = 65534\n\t\tsupported\n\tnot\tenabled\n\tnot\tlocked\n\tnot\tfrozen\n"
          "\tnot\texpired: security count\n\tnot\tsupported: enhanced erase\n\t4min for SECURITY ERASE UNIT. ")
elif "--security-erase" in args:
    open(disk, "wb").write(bytes(os.path.getsize(disk)))
elif "--security-erase-enhanced" in args:
    print("SG_IO: bad/missing sense data\nSECURITY_ERASE: Input/output error")
'''


@pytest.fixture
def bench(tmp_path, monkeypatch):
    loader = SourceFileLoader("refurb_agent", str(AGENT))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("refurb_agent", loader))
    loader.exec_module(mod)
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    for name, text in (("nvme", NVME), ("hdparm", HDPARM)):
        f = tmp_path / name
        f.write_text(text.format(python=sys.executable, here=str(tmp_path)))
        f.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setattr(mod, "SAMPLE_COUNT", 4)
    (tmp_path / "state").write_text("1")   # an earlier sanitize completed: must not be mistaken for this one

    def disk(name, mode=""):
        (tmp_path / "mode").write_text(mode)
        (tmp_path / name).write_bytes(bytes(8 << 20))   # already empty, like after a previous wipe
        return {"slot": f"..{tmp_path}/{name}", "size": 8 << 20}
    return mod, disk


@pytest.mark.parametrize("mode, status, text", [
    ("zero", "success", "5/5 blocks blank"),
    ("ones", "success", "5/5 blocks blank"),
    ("crypto", "success", "5/5 blocks with data changed"),
    ("ignored", "failed", "0/5 blocks blank"),
])
def test_nvme_sanitize(bench, mode, status, text):
    mod, disk = bench
    r = mod._erase_nvme(disk("nvme0n1", mode))
    assert r["status"] == status and text in r["verify"], r
    assert "sanitize completed (sstat 0x101)" in r["log"]


def test_nvme_sanitize_rejected(bench):
    mod, disk = bench
    r = mod._erase_nvme(disk("nvme0n1", "reject"))
    assert r["status"] == "failed" and "Access Denied" in r["log"] and "completed" not in r["log"]


def test_nvme_sanitize_that_never_starts_gives_up(bench, monkeypatch):
    mod, disk = bench
    monkeypatch.setattr(mod, "_nvme_sanitize_state", lambda ctrl: None)
    log = []
    assert mod._nvme_wait_sanitize("/dev/nvme0", log) is False and "cannot be read" in log[-1]


def test_ata_drive_without_enhanced_erase_gets_the_normal_one(bench):
    mod, disk = bench
    r = mod._erase_ata(disk("sda"))
    assert r["status"] == "success" and r["method"] == "ATA Secure Erase", r
