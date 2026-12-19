import os
import sys
import tempfile
from pathlib import Path

import pytest

_tmp = tempfile.mkdtemp(prefix="refurb-test-")
os.environ["REFURB_DATABASE_URL"] = f"sqlite:///{Path(_tmp) / 'test.db'}"
os.environ["REFURB_DATA_DIR"] = _tmp
os.environ["REFURB_INCOMING_SCAN_INTERVAL"] = "0"
os.environ["REFURB_AGENT_TOKEN"] = "testtoken"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        c.headers["X-Agent-Token"] = "testtoken"
        yield c


SAMPLE_INVENTORY = {
    "serial": "5CG1234ABC",
    "manufacturer": "HP",
    "model": "EliteBook 840 G6",
    "product_name": "HP EliteBook 840 G6",
    "chassis": "laptop",
    "cpu": "Intel Core i5-8365U",
    "ram_total_mb": 16384,
    "gpu": "Intel UHD Graphics 620",
    "has_tpm2": True,
    "secure_boot": False,
    "win11_capable": True,
    "oem_windows_key": "NKJFK-GPHP7-G8C3J-P6JXR-HQRJR",
    "battery": {"design_capacity": 50000, "full_capacity": 41000, "health_percent": 82, "unit": "mWh"},
    "components": [
        {"kind": "disk", "vendor": "Samsung", "model": "MZVLB256HAHQ", "serial": "S4ELNX0M123456", "size": 256060514304,
         "health": {"smart_passed": True, "percent_used": 12, "reallocated": 0}, "attributes": {"bus": "nvme"}},
        {"kind": "ram", "vendor": "SK Hynix", "model": "HMA81GS6CJR8N-VK", "serial": "12345678", "size": 8192, "slot": "DIMM 0"},
        {"kind": "ram", "vendor": "SK Hynix", "model": "HMA81GS6CJR8N-VK", "serial": "87654321", "size": 8192, "slot": "DIMM 1"},
        {"kind": "battery", "vendor": "HP", "model": "SS03XL", "serial": "BAT001", "health": {"health_percent": 82}},
    ],
    "raw": {"msdm_checked": True},
    "agent_version": "test",
}

SAMPLE_NWIPE_LOG = """[2026/12/19 10:00:01] notice: nwipe 0.38
[2026/12/19 10:00:01] info: Found /dev/nvme0n1, NVMe, 256 GB, MZVLB256HAHQ, S/N=S4ELNX0M123456
[2026/12/19 10:00:05] notice: Starting wipe, method: Zero Fill, rounds: 1, verify: Last Pass
[2026/12/19 10:41:12] notice: ******************************** Drive Status ************************************
[2026/12/19 10:41:12] notice: !    Device | Status | Thru-put | HH:MM:SS | Model/Serial Number
[2026/12/19 10:41:12] notice: ! /dev/nvme0n1 | Erased | 105 MB/s | 00:41:07 | MZVLB256HAHQ/S4ELNX0M123456
[2026/12/19 10:41:12] notice: ********************************************************************************
"""
