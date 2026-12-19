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
