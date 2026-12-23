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

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import WipeRecord, utcnow
from . import devices as devsvc

SUCCESS_WORDS = re.compile(r"\b(ERASED|SUCCESS(?:FUL(?:LY)?)?|WIPED|BLANKED|PASSED)\b", re.I)
FAIL_WORDS = re.compile(r"\b(FAIL(?:ED|URE)?|ABORT(?:ED)?|ERROR|INCOMPLETE)\b", re.I)
SERIAL_RE = re.compile(r"(?:Serial(?:\s*(?:Number|No\.?|#))?|S/N)\s*[:=]?\s*([A-Za-z0-9][A-Za-z0-9_.\-]{3,})", re.I)
MODEL_RE = re.compile(r"(?:Model|Drive\s*Model|Device\s*Model)\s*[:=]\s*([^\n|]{3,80})", re.I)
METHOD_RE = re.compile(r"(?:Method|Erasure\s*Method|Wipe\s*Method)\s*[:=]\s*([^\n|,]{3,60})", re.I)
ROUNDS_RE = re.compile(r"(?:Rounds|Passes)\s*[:=]\s*(\d+)", re.I)
VERIFY_RE = re.compile(r"Verif(?:y|ication)\s*(?:Mode|Type)?\s*[:=]\s*([^\n|]{2,30})", re.I)
TIME_RE = re.compile(r"(Start(?:ed)?|End(?:ed)?|Finish(?:ed)?)\s*(?:time|at)?\s*[:=]\s*([0-9]{4}[-/][0-9]{2}[-/][0-9]{2}[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)", re.I)
# nwipe log summary table rows:  ! /dev/sda  | Erased | 85 MB/s | 00:30:12 | SAMSUNG SSD 860/S3Z2NB0K123456A
TABLE_ROW_RE = re.compile(r"^.*?((?:/dev/)?(?!Device\b)[A-Za-z][\w./-]*)\s*\|\s*([A-Za-z]+)\s*\|[^|]*\|[^|]*\|\s*(.+?)\s*$", re.M)
SIZE_RE = re.compile(r"^\s*[\d.,]+\s*[KMGT]i?B\s*$", re.I)
LOG_TS_RE = re.compile(r"^\[(\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})\]\s+\w+:\s+(.*)$", re.M)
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


def _devname(x: str) -> str:
    return x[5:] if x.startswith("/dev/") else x


def parse(text: str, certificate: bool = False) -> list[dict]:
    """Return one dict per drive found in the text. `certificate`: the text came from a PDF, which is always about
    exactly one drive even when it names neither serial nor model in a form we recognise."""
    drives: dict[str, dict] = {}

    for m in FOUND_RE.finditer(text):
        serial = m.group(5).strip()
        a, b = m.group(3).strip(), m.group(4).strip()
        model, size = (b, a) if SIZE_RE.match(a) else (a, b)
        drives[serial.lower()] = {"serial": serial, "model": model, "size": size, "device": m.group(1), "status": "unknown"}

    for m in TABLE_ROW_RE.finditer(text):
        model_serial = m.group(3)
        status_word = m.group(2)
        if status_word.lower() == "status" or m.group(1).lower().endswith("device"):
            continue  # the table header
        model, serial = (model_serial.rsplit("/", 1) + [None])[:2] if "/" in model_serial else (model_serial, None)
        key = (serial or m.group(1)).lower()
        if key not in drives:
            by_dev = {_devname(d.get("device", "")): k for k, d in drives.items()}
            key = by_dev.get(_devname(m.group(1)), key)
        entry = drives.setdefault(key, {"serial": serial, "model": model.strip() if model else None, "device": m.group(1)})
        if serial and not entry.get("serial"):
            entry["serial"] = serial
        entry["status"] = "success" if SUCCESS_WORDS.search(status_word) else "failed" if FAIL_WORDS.search(status_word) else "unknown"

    if not drives:
        # PDF certificate or a free-form log: one drive per document is the common case
        serial_match = SERIAL_RE.search(text)
        serial = serial_match.group(1) if serial_match else None
        model_match = MODEL_RE.search(text)
        if not certificate and not serial and not model_match:
            # A text log naming neither a drive serial nor a model: nwipe ran but found no drive. Recording a
            # "success" for no drive would let the pipeline believe the machine was wiped.
            return []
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
    if started is None or finished is None:
        # nwipe log: "[YYYY/MM/DD HH:MM:SS] notice: Starting round 1 of 1 on /dev/x" ... "Finished final round"
        stamps = [(_parse_time(ts), msg) for ts, msg in LOG_TS_RE.findall(text)]
        for t, msg in stamps:
            if started is None and t and msg.startswith("Starting round"):
                started = t
            if t and (msg.startswith("Finished final round") or msg.startswith("Nwipe successfully")):
                finished = t
        if finished is None and stamps and stamps[-1][0]:
            finished = stamps[-1][0]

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


def is_system_report(filename: str) -> bool:
    """nwipe also writes nwipe_system_report_*.pdf (host info, no drive): keep the file, make no wipe record."""
    name = re.sub(r"^\d{8}-\d{6}-", "", Path(filename).name.lower())
    return name.startswith("nwipe_system_report") or name.startswith("pre-wipe")


def find_duplicate(db: Session, data: bytes, filename: str) -> list[WipeRecord]:
    """The same upload sent twice (hook retry) must not create a second record."""
    name = Path(filename).name
    out: list[WipeRecord] = []
    for existing in settings.certificates_dir.glob(f"*-{name}"):
        try:
            if existing.stat().st_size == len(data) and existing.read_bytes() == data:
                out += list(db.scalars(select(WipeRecord).where((WipeRecord.pdf_path == str(existing)) | (WipeRecord.log_path == str(existing)))))
                if out:
                    return out
        except OSError:
            continue
    return out


def reparse(db: Session, rec: WipeRecord) -> WipeRecord:
    """Re-run the parser on a stored file (after a parser fix) and refresh the record's fields."""
    path = Path(rec.pdf_path or rec.log_path or "")
    if not path.exists():
        return rec
    text = extract_text(path)
    parsed = parse(text, certificate=path.suffix.lower() == ".pdf")
    pick = next((d for d in parsed if rec.drive_serial and (d.get("serial") or "").lower() == rec.drive_serial.lower()), None) \
        or (parsed[0] if parsed else None)
    if pick:
        rec.drive_serial = pick.get("serial") or rec.drive_serial
        rec.drive_model = pick.get("model") or rec.drive_model
        rec.method = pick.get("method") or rec.method
        rec.rounds = pick.get("rounds") or rec.rounds
        rec.verify = pick.get("verify") or rec.verify
        rec.status = pick.get("status", rec.status)
        rec.started_at = pick.get("started_at") or rec.started_at
        rec.finished_at = pick.get("finished_at") or rec.finished_at
        rec.summary = text[:4000]
    if rec.drive_serial and not rec.component_id:
        comp = devsvc.find_component_by_serial(db, rec.drive_serial)
        if comp is not None:
            rec.component_id = comp.id
            rec.device_id = rec.device_id or comp.device_id
    if not rec.device_id and rec.system_serial:
        dev = devsvc.get_by_serial(db, rec.system_serial)
        if dev is not None:
            rec.device_id = dev.id
    db.flush()
    if rec.device_id:
        from ..models import Device
        d = db.get(Device, rec.device_id)
        if d is not None:
            db.refresh(d)
            if rec.component_id is None:
                devsvc.attach_wipe(db, d, rec)
                db.flush()
                db.refresh(d)
            devsvc.recompute_wipe_status(db, d)
    return rec


def import_file(db: Session, stored: Path, *, source: str, system_serial: str | None = None,
                drive_serial_hint: str | None = None, asset_tag: str | None = None) -> list[WipeRecord]:
    if is_system_report(stored.name):
        return []
    text = extract_text(stored)
    parsed = parse(text, certificate=stored.suffix.lower() == ".pdf")
    records: list[WipeRecord] = []
    dev = devsvc.find(db, asset_tag, system_serial)

    for d in parsed:
        serial = d.get("serial") or drive_serial_hint
        comp = devsvc.find_component_by_serial(db, serial) if serial else None
        if comp is None and dev is not None:
            comp = devsvc.match_disk(dev, serial, d.get("model"))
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
            devsvc.attach_wipe(db, comp.device, rec, component=comp)  # backfill serial/model on the disk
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


def record_hardware_wipe(db: Session, dev, body) -> WipeRecord:
    """Store the agent's hardware-erase result as a certificate file plus a WipeRecord on the matching disk."""
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    status = "success" if body.status == "success" else "failed"
    lines = [
        f"{settings.company_name} - drive erasure record",
        f"Generated: {stamp} UTC",
        f"Asset tag: {dev.asset_tag}",
        f"System serial: {dev.serial or ''}",
        f"System: {dev.title}",
        "",
        f"Drive model: {body.drive_model or ''}",
        f"Serial number: {body.drive_serial or ''}",
        f"Size: {body.drive_size or ''} bytes",
        f"Device: {body.device_node or ''}",
        f"Method: {body.method}",
        f"Verification: {body.verify or 'none'}",
        f"Start time: {body.started_at:%Y-%m-%d %H:%M:%S}" if body.started_at else "Start time: -",
        f"End time: {body.finished_at:%Y-%m-%d %H:%M:%S}" if body.finished_at else "End time: -",
        f"Result: {'ERASED' if status == 'success' else 'FAILED'}" + (f" ({body.reason})" if body.reason else ""),
        "",
        "Tool output:",
        (body.log or "").strip(),
        "",
    ]
    safe_serial = re.sub(r"[^A-Za-z0-9_-]", "_", body.drive_serial or "nodrive")
    stored = settings.certificates_dir / f"{stamp}-hwwipe-{dev.asset_tag}-{safe_serial}.txt"
    stored.write_text("\n".join(lines), encoding="utf-8")
    rec = WipeRecord(device_id=dev.id, drive_serial=body.drive_serial, drive_model=body.drive_model,
                     system_serial=devsvc.clean_serial(body.serial) or dev.serial, method=body.method, rounds=1,
                     verify=body.verify, status=status, started_at=body.started_at, finished_at=body.finished_at or utcnow(),
                     source="agent", log_path=str(stored), summary="\n".join(lines)[:4000])
    comp = devsvc.find_component_by_serial(db, body.drive_serial) if body.drive_serial else None
    if comp is not None and comp.device_id != dev.id:
        comp = None
    devsvc.attach_wipe(db, dev, rec, component=comp)
    db.add(rec)
    db.flush()
    db.refresh(dev)
    devsvc.recompute_wipe_status(db, dev, actor="agent")
    return rec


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
