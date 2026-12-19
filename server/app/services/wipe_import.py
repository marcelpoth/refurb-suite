"""Turn nwipe / ShredOS output (PDF certificates and text logs) into WipeRecords.

Parsing is deliberately forgiving: nwipe's exact wording has changed between releases,
so we look for serial numbers, models, a method and a pass/fail word anywhere in the text.
Anything we cannot match to a known drive is kept as an unmatched record for manual linking.
"""
from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import settings
from ..models import WipeRecord, utcnow
from . import devices as devsvc

SUCCESS_WORDS = re.compile(r"\b(ERASED|SUCCESS(?:FUL)?|WIPED|BLANKED|PASSED)\b", re.I)
FAIL_WORDS = re.compile(r"\b(FAIL(?:ED|URE)?|ABORT(?:ED)?|ERROR|INCOMPLETE)\b", re.I)
SERIAL_RE = re.compile(r"(?:Serial(?:\s*(?:Number|No\.?|#))?|S/N)\s*[:=]?\s*([A-Za-z0-9][A-Za-z0-9_.\-]{3,})", re.I)
MODEL_RE = re.compile(r"(?:Model|Drive\s*Model|Device\s*Model)\s*[:=]\s*([^\n|]{3,80})", re.I)
METHOD_RE = re.compile(r"(?:Method|Erasure\s*Method|Wipe\s*Method)\s*[:=]\s*([^\n|,]{3,60})", re.I)
ROUNDS_RE = re.compile(r"(?:Rounds|Passes)\s*[:=]\s*(\d+)", re.I)
VERIFY_RE = re.compile(r"Verif(?:y|ication)\s*(?:Mode|Type)?\s*[:=]\s*([^\n|]{2,30})", re.I)
TIME_RE = re.compile(r"(Start(?:ed)?|End(?:ed)?|Finish(?:ed)?)\s*(?:time|at)?\s*[:=]\s*([0-9]{4}[-/][0-9]{2}[-/][0-9]{2}[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)", re.I)
# nwipe log summary table rows:  ! /dev/sda  | Erased | 85 MB/s | 00:30:12 | SAMSUNG SSD 860/S3Z2NB0K123456A
TABLE_ROW_RE = re.compile(r"(/dev/\S+)\s*\|\s*([A-Za-z]+)\s*\|[^|]*\|[^|]*\|\s*(.+?)\s*$", re.M)
# nwipe device discovery lines:  Found /dev/sda, ATA, 500 GB, SAMSUNG SSD 860, S/N=S3Z2NB0K123456A
FOUND_RE = re.compile(r"Found\s+(/dev/\S+),\s*([^,]+),\s*([^,]+),\s*([^,]+),\s*S/N=(\S+)", re.I)


def extract_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            return "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:  # corrupt or encrypted PDF
            return f"[could not read pdf: {exc}]"
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _parse_time(value: str) -> datetime | None:
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None


def parse(text: str) -> list[dict]:
    """Return one dict per drive found in the text."""
    drives: dict[str, dict] = {}

    for m in FOUND_RE.finditer(text):
        serial = m.group(5).strip()
        drives[serial.lower()] = {"serial": serial, "model": m.group(4).strip(), "device": m.group(1), "status": "unknown"}

    for m in TABLE_ROW_RE.finditer(text):
        model_serial = m.group(3)
        status_word = m.group(2)
        model, serial = (model_serial.rsplit("/", 1) + [None])[:2] if "/" in model_serial else (model_serial, None)
        key = (serial or m.group(1)).lower()
        entry = drives.setdefault(key, {"serial": serial, "model": model.strip() if model else None, "device": m.group(1)})
        entry["status"] = "success" if SUCCESS_WORDS.search(status_word) else "failed" if FAIL_WORDS.search(status_word) else "unknown"

    if not drives:
        # PDF certificate or a free-form log: one drive per document is the common case
        serial_match = SERIAL_RE.search(text)
        serial = serial_match.group(1) if serial_match else None
        model_match = MODEL_RE.search(text)
        status = "success" if SUCCESS_WORDS.search(text) and not re.search(r"\bFAILED\b", text) else "failed" if FAIL_WORDS.search(text) else "unknown"
        drives[(serial or "?").lower()] = {"serial": serial, "model": model_match.group(1).strip() if model_match else None, "status": status}

    method = METHOD_RE.search(text)
    rounds = ROUNDS_RE.search(text)
    verify = VERIFY_RE.search(text)
    started = finished = None
    for m in TIME_RE.finditer(text):
        t = _parse_time(m.group(2))
        if m.group(1).lower().startswith("start"):
            started = started or t
        else:
            finished = t or finished

    for d in drives.values():
        d.setdefault("status", "unknown")
        d["method"] = method.group(1).strip() if method else None
        d["rounds"] = int(rounds.group(1)) if rounds else None
        d["verify"] = verify.group(1).strip() if verify else None
        d["started_at"] = started
        d["finished_at"] = finished
    return list(drives.values())


def store_file(src: Path | bytes, filename: str) -> Path:
    """Copy a certificate into the archive folder, keeping the name unique."""
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:120]
    dest = settings.certificates_dir / f"{stamp}-{safe}"
    if isinstance(src, Path):
        shutil.copy2(src, dest)
    else:
        dest.write_bytes(src)
    return dest


def import_file(db: Session, stored: Path, *, source: str, system_serial: str | None = None,
                drive_serial_hint: str | None = None, asset_tag: str | None = None) -> list[WipeRecord]:
    text = extract_text(stored)
    parsed = parse(text)
    records: list[WipeRecord] = []
    dev = devsvc.find(db, asset_tag, system_serial)

    for d in parsed:
        serial = d.get("serial") or drive_serial_hint
        comp = devsvc.find_component_by_serial(db, serial) if serial else None
        rec = WipeRecord(
            drive_serial=serial, drive_model=d.get("model"), system_serial=devsvc.clean_serial(system_serial),
            method=d.get("method"), rounds=d.get("rounds"), verify=d.get("verify"), status=d.get("status", "unknown"),
            started_at=d.get("started_at"), finished_at=d.get("finished_at"), source=source,
            summary=text[:4000],
        )
        if stored.suffix.lower() == ".pdf":
            rec.pdf_path = str(stored)
        else:
            rec.log_path = str(stored)
        if comp is not None:
            rec.component_id = comp.id
            rec.device_id = comp.device_id
        elif dev is not None:
            rec.device_id = dev.id
        db.add(rec)
        records.append(rec)
    db.flush()

    touched = {r.device_id for r in records if r.device_id}
    for device_id in touched:
        from ..models import Device
        d = db.get(Device, device_id)
        if d is not None:
            db.refresh(d)
            devsvc.recompute_wipe_status(db, d)
    return records


def scan_incoming(db: Session) -> int:
    """Import every file dropped in the incoming folder (FTP target, USB copy). Returns count."""
    count = 0
    for path in sorted(settings.incoming_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in (".pdf", ".txt", ".log"):
            continue
        if path.stat().st_mtime > utcnow().timestamp() - 5:
            continue  # still being written
        stored = store_file(path, path.name)
        import_file(db, stored, source="incoming")
        shutil.move(str(path), settings.processed_dir / path.name)
        count += 1
    if count:
        db.commit()
    return count
