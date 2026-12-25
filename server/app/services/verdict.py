"""The buyer-facing summary of a device: one line, a list of checks, what was not tested, and the data-wipe proof.

Built from what the bench already recorded (inventory health data, burn-in, functional test, Windows install, wipe
records). Nothing here changes the device; it only reads it. Used by the public report page behind the QR label.
"""
from __future__ import annotations

import re
from datetime import datetime

from ..config import settings
from ..models import Device, TestRun, WipeRecord

PASS, WATCH, FAIL, UNTESTED = "pass", "watch", "fail", "untested"

# NIST SP 800-88 sanitisation level of a wipe method. Hardware commands that erase every block or the encryption key
# are "Purge"; software overwrites are "Clear". Anything else is reported as the method text alone.
PURGE_RE = re.compile(r"sanitize|crypto|secure[\s_-]*erase|enhanced|block erase|nvme format|format nvm", re.I)
CLEAR_RE = re.compile(r"zero|prng|random|dod|gutmann|overwrite|ones|fill|verify", re.I)


def nist_level(method: str | None) -> str | None:
    if not method:
        return None
    if PURGE_RE.search(method):
        return "Purge"
    if CLEAR_RE.search(method):
        return "Clear"
    return None


def _latest(dev: Device, kind: str) -> TestRun | None:
    runs = [t for t in dev.tests if t.kind == kind and t.status in ("pass", "fail")]
    return sorted(runs, key=lambda t: (t.finished_at or t.created_at, t.id))[-1] if runs else None


def _best_wipe(recs: list[WipeRecord]) -> WipeRecord | None:
    ok = [w for w in recs if w.status == "success"]
    pool = ok or recs
    return sorted(pool, key=lambda w: (bool(w.method), w.finished_at or w.created_at))[-1] if pool else None


def checks(dev: Device, include_wipe: bool = True) -> list[dict]:
    """Every check as {key, result, detail} with detail in neutral, number-only form; the template words it.

    include_wipe=False leaves the erasure rows out: the public page does not show them."""
    out: list[dict] = []
    burn = _latest(dev, "burnin")
    func = _latest(dev, "functional")
    res = burn.results if burn else {}
    problems = res.get("problems") or []

    # Battery (laptops): thresholds are the grading settings
    if dev.battery_health is not None:
        pct = dev.battery_health
        r = PASS if pct >= settings.battery_grade_a else WATCH if pct >= settings.battery_grade_c else FAIL
        out.append({"key": "battery", "result": r, "detail": {"percent": pct, "ok_from": settings.battery_grade_a}})

    # Drives: health from SMART at inventory and after burn-in
    for d in dev.disks:
        h = d.health or {}
        after = ((res.get("disk") or {}).get(d.slot or "") or {}).get("smart_after") or {}
        bad = any((h.get(k) or after.get(k)) for k in ("reallocated", "pending", "uncorrectable", "media_errors"))
        failed = h.get("smart_passed") is False or after.get("smart_passed") is False
        worn = (h.get("percent_used") or 0) >= settings.ssd_wear_fail_percent
        r = FAIL if failed or worn else WATCH if bad or (h.get("percent_used") or 0) >= 70 else PASS if h else UNTESTED
        out.append({"key": "drive", "result": r, "detail": {"model": d.model, "size": d.size_human, "wear": h.get("percent_used"),
                                                             "hours": h.get("power_on_hours"), "bad_sectors": bad, "smart_failed": failed}})

    # Memory and processor: the burn-in (stress-ng --verify, temperatures, throttling)
    if burn:
        mem_fail = any("stress-ng" in p or "machine check" in p for p in problems)
        out.append({"key": "memory", "result": FAIL if mem_fail else PASS,
                    "detail": {"gb": (dev.ram_total_mb or 0) // 1024, "minutes": res.get("minutes")}})
        hot = any("temperature" in p for p in problems)
        thr = res.get("throttle_pct")
        slow = any("throttled" in p for p in problems)
        r = FAIL if hot or slow else WATCH if (thr or 0) > 25 else PASS
        out.append({"key": "processor", "result": r, "detail": {"peak_c": res.get("peak_temp_c"), "throttle_pct": thr}})
        for slot, v in (res.get("disk") or {}).items():
            if isinstance(v, dict) and "read_MBps" in v:
                out.append({"key": "disk_speed", "result": FAIL if v.get("errors") else PASS,
                            "detail": {"slot": slot, "read": v.get("read_MBps"), "write": v.get("write_MBps")}})
    else:
        out.append({"key": "memory", "result": UNTESTED, "detail": {"gb": (dev.ram_total_mb or 0) // 1024}})
        out.append({"key": "processor", "result": UNTESTED, "detail": {}})

    # Functional test: every step the technician went through
    steps = ("screen", "video_out", "keyboard", "touchpad", "webcam", "microphone", "speakers", "ports", "charging", "wireless", "power")
    fres = func.results if func else {}
    for s in steps:
        v = fres.get(s)
        if isinstance(v, dict) and v.get("result") in ("pass", "fail"):
            out.append({"key": s, "result": PASS if v["result"] == "pass" else FAIL, "detail": {"note": v.get("note")}})
        elif s in ("keyboard", "touchpad", "webcam", "microphone", "speakers", "ports", "wireless") and func is None \
                and dev.chassis in ("laptop", "tablet"):
            out.append({"key": s, "result": UNTESTED, "detail": {}})

    # Wi-Fi seen by the agent, firmware facts
    wifi = (dev.hardware.get("raw") or {}).get("wifi_networks")
    if wifi is not None:
        out.append({"key": "wifi", "result": PASS if wifi else WATCH, "detail": {"networks": wifi}})
    if dev.has_tpm2 is not None:
        out.append({"key": "tpm", "result": PASS if dev.has_tpm2 else WATCH, "detail": {}})

    # Windows
    if dev.windows_installed_at:
        out.append({"key": "windows", "result": PASS, "detail": {"edition": dev.windows_edition, "activation": dev.windows_activation,
                                                                  "date": dev.windows_installed_at}})

    # Data wipe: one check per disk the machine has
    for d in (dev.disks if include_wipe else []):
        best = _best_wipe(list(d.wipes))
        out.append({"key": "wipe", "result": PASS if best and best.status == "success" else FAIL if best else UNTESTED,
                    "detail": {"model": d.model, "serial": d.serial, "method": best.method if best else None}})
    return out


def wipe_rows(dev: Device) -> list[dict]:
    """One row per drive for the data-wipe section, loose certificates (drives since removed) included."""
    rows, seen = [], set()

    def row(model, serial, size, recs):
        seen.update(w.id for w in recs)
        best = _best_wipe(recs)
        ok = any(w.status == "success" for w in recs)
        return {"model": model, "serial": serial, "size": size, "ok": ok, "any": bool(recs),
                "method": best.method if best else None, "verify": best.verify if best else None,
                "nist": nist_level(best.method) if best else None, "started": best.started_at if best else None,
                "finished": (best.finished_at or best.created_at) if best else None,
                "certificate_id": best.id if best and (best.pdf_path or best.log_path) else None,
                "source": best.source if best else None}

    for d in dev.disks:
        rows.append(row(d.model, d.serial, d.size_human, list(d.wipes)))
    loose: dict[str, list] = {}
    for w in dev.wipes:
        if w.id not in seen:
            loose.setdefault(w.drive_serial or f"#{w.id}", []).append(w)
    for serial, recs in loose.items():
        rows.append(row(recs[0].drive_model, serial if not serial.startswith("#") else None, "", recs))
    return rows


def summary(dev: Device, include_wipe: bool = True) -> dict:
    cs = checks(dev, include_wipe)
    tested = [c for c in cs if c["result"] != UNTESTED]
    failed = [c for c in cs if c["result"] == FAIL]
    watch = [c for c in cs if c["result"] == WATCH]
    untested = [c for c in cs if c["result"] == UNTESTED]
    verdict = "fail" if failed else "watch" if watch else "pass" if tested else "untested"
    checked_at = max([t.finished_at or t.created_at for t in dev.tests] + [dev.last_seen_at or dev.created_at])
    return {"checks": cs, "tested": len(tested), "failed": len(failed), "watch": len(watch), "untested": untested,
            "verdict": verdict, "wipes": wipe_rows(dev), "checked_at": checked_at}


def latest_report_pdf(dev: Device):
    """The newest stored condition report for this device, if one was ever generated."""
    reports = settings.data_dir / "reports"
    files = sorted(reports.glob(f"{dev.asset_tag}-*.pdf")) if reports.exists() else []
    return files[-1] if files else None


def fmt_dt(v: datetime | None) -> str:
    return v.strftime("%Y-%m-%d %H:%M") if v else ""
