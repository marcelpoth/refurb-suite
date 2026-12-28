from app.services import wipe_import

from .conftest import SAMPLE_NWIPE_LOG


def test_parse_nwipe_log_table():
    drives = wipe_import.parse(SAMPLE_NWIPE_LOG)
    assert len(drives) == 1
    d = drives[0]
    assert d["serial"] == "S4ELNX0M123456"
    assert d["model"] == "MZVLB256HAHQ"
    assert d["status"] == "success"
    assert d["method"] == "Zero Fill"
    assert d["rounds"] == 1


def test_parse_pdf_like_text():
    text = """Erasure Certificate
    Business: Yardlo AB
    Model: WDC WD5000LPCX
    Serial Number: WX11A12345
    Method: PRNG Stream
    Rounds: 1
    Verification: Last Pass
    Start time: 2026-12-19 09:00:00
    End time: 2026-12-19 11:30:00
    Result: ERASED
    """
    d = wipe_import.parse(text)[0]
    assert d["serial"] == "WX11A12345"
    assert d["model"].startswith("WDC")
    assert d["status"] == "success"
    assert d["started_at"].hour == 9 and d["finished_at"].hour == 11


def test_parse_failed():
    text = "Model: X\nSerial: ABC123\nResult: FAILED"
    assert wipe_import.parse(text)[0]["status"] == "failed"


NWIPE_2025_LOG = """[2026/08/24 00:28:31]    info: ShredOS v2025.11_32_x86-64_v0.43.1
[2026/08/24 00:28:39]  notice: Found /dev/nvme0n1, NVME    , PM991a NVMe Samsung 256GB,  256 GB, S/N=S660NE2R977138
[2026/08/24 00:28:39]    info: system-serial-number = DBR07L3
[2026/08/24 00:28:39]  notice: Starting method 'Fill With Zeros' on /dev/nvme0n1
[2026/08/24 00:28:39]  notice: Starting round 1 of 1 on /dev/nvme0n1
[2026/12/19 17:17:53]  notice: Finished final round 1 of 1 on /dev/nvme0n1

******************************** Error Summary *********************************
!   Device | Pass Errors | Verifications Errors | Fdatasync I\\O Errors
--------------------------------------------------------------------------------
   nvme0n1 |           0 |                    0 |                    0
********************************************************************************

********************************* Drive Status *********************************
!   Device | Status | Thru-put | HH:MM:SS | Model/Serial Number
--------------------------------------------------------------------------------
   nvme0n1 | Erased |  399 MB/s | 2824:49:14 | PM991a NVMe Samsu/S660NE2R977138
--------------------------------------------------------------------------------
[2026/12/19 17:17:55] Total Throughput  399 MB/s, Fill With Zeros, 1R+NB+VL
********************************************************************************

Creating PDF report in .

[2026/12/19 17:17:55]    info: Nwipe successfully completed. See summary table for details.
"""


def test_parse_nwipe_2025_table_without_dev_prefix():
    from app.services.wipe_import import parse
    drives = parse(NWIPE_2025_LOG)
    assert len(drives) == 1
    d = drives[0]
    assert d["serial"] == "S660NE2R977138" and d["status"] == "success"
    assert d["model"] == "PM991a NVMe Samsung 256GB"
    assert d["started_at"].year == 2026 and d["finished_at"].hour == 17 and d["finished_at"].minute == 17


def test_base64_upload_and_duplicate(client):
    import base64, copy
    from .conftest import SAMPLE_INVENTORY
    inv = copy.deepcopy(SAMPLE_INVENTORY); inv["serial"] = "B64-HOST"; inv["asset_tag"] = None
    inv["components"] = [{"kind": "disk", "model": "PM991a", "serial": "S660NE2R977138", "size": 256 * 10**9, "attributes": {"bus": "nvme"}}]
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    raw = NWIPE_2025_LOG.encode() + b"\x00binary tail"          # a NUL byte, as in a PDF
    enc = base64.b64encode(raw)
    headers = {"X-Filename": "nwipe_log_test.txt", "X-System-Serial": "B64-HOST", "Content-Transfer-Encoding": "base64"}
    r = client.post("/api/ingest/wipe-file", content=enc, headers=headers)
    assert r.status_code == 200, r.text
    rec = r.json()["records"][0]
    assert rec["status"] == "success" and rec["matched_device"] == tag
    # stored bytes are the decoded original
    cert = client.get(f"/certificates/{rec['id']}")
    assert cert.content == raw
    # the same upload again creates no second record
    r2 = client.post("/api/ingest/wipe-file", content=enc, headers=headers).json()
    assert r2["duplicate"] is True and r2["records"][0]["id"] == rec["id"]
    # the device is wiped now, even though it was already inventoried
    assert client.get(f"/api/devices/{tag}").json()["status"] == "wiped"
    # system reports are stored but make no record
    r3 = client.post("/api/ingest/wipe-file", content=b"%PDF-1.3 host report", headers={"X-Filename": "nwipe_system_report_x.pdf", "X-System-Serial": "B64-HOST"}).json()
    assert r3["records"] == []
    assert client.post("/api/wipes/reparse").json()["reparsed"] >= 1


def test_pre_wipe_config_and_localtime(client):
    import io
    from zoneinfo import ZoneInfo
    import datetime as dt
    r = client.get("/api/wipe/config.sh")
    assert r.status_code == 200 and "BUSINESS_NAME='Yardlo AB'" in r.text and "UTC_NOW='20" in r.text
    assert "ASSET_TAG=''" in r.text   # unknown machine: the tag line stays off the certificate
    tag = client.post("/api/devices", json={"serial": "CONF-1"}).json()["asset_tag"]
    assert f"ASSET_TAG='{tag}'" in client.get("/api/wipe/config.sh", headers={"X-System-Serial": "CONF-1"}).text
    assert "POSIX_TZ='CET-1CEST,M3.5.0,M10.5.0/3'" in r.text
    r = client.get("/api/wipe/localtime")
    assert r.status_code == 200 and r.content.startswith(b"TZif2")
    z = ZoneInfo.from_file(io.BytesIO(r.content), key="test")
    assert dt.datetime(2026, 12, 19, 17, 0, tzinfo=dt.timezone.utc).astimezone(z).hour == 18
    assert dt.datetime(2026, 7, 1, 12, 0, tzinfo=dt.timezone.utc).astimezone(z).hour == 14
    # the pre-wipe diagnostics file is stored without creating a wipe record
    r = client.post("/api/ingest/wipe-file", content=b"== nwipe --help\n", headers={"X-Filename": "pre-wipe.log", "X-System-Serial": "X"}).json()
    assert r["records"] == []
