"""Customer datasheet: the facts about one machine, as the public page (/r/<token>) and as a PDF to send with it.

Both outputs are built from the same rows, so they cannot drift apart. No erasure records, no prices, no portal links:
a buyer reads this.
"""
from __future__ import annotations

import io

import segno
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from ..config import settings
from ..models import Device
from ..public_text import TEXT
from . import verdict
from .devices import clean_manufacturer
from .report import _s


def _ram(dev: Device, t: dict) -> str:
    if not dev.ram_total_mb:
        return "–"
    mods = [c for c in dev.components if c.kind == "ram"]
    out = f"{dev.ram_total_mb // 1024} GB"
    if mods:
        a = mods[0].attributes or {}
        kind = " ".join(x for x in (a.get("type"), a.get("speed")) if x)
        out += f" ({len(mods)} × {mods[0].size_human}{', ' + kind if kind else ''})"
    return out


def _storage(dev: Device) -> str:
    rows = []
    for d in dev.disks:
        a = d.attributes or {}
        rows.append(" ".join(x for x in (d.size_human, a.get("type") or ("NVMe SSD" if (a.get("bus") or "") == "nvme" else None), d.model) if x))
    return "\n".join(rows) or dev.storage_summary or "–"


def _os(dev: Device, t: dict) -> str | None:
    if not dev.windows_installed_at:
        return None
    act = (dev.windows_activation or "").lower()
    state = t["activated"] if "licens" in act or "activated" in act else (dev.windows_activation or "")
    return f"Windows 11 {dev.windows_edition or ''}".strip() + f", {t['installed']} {dev.windows_installed_at:%Y-%m-%d}" + (f", {state}" if state else "")


def facts(dev: Device, lang: str) -> dict:
    """Sections of (label, value) rows plus the test summary, in the given language."""
    t = TEXT.get(lang, TEXT["sv"])
    s = verdict.summary(dev, include_wipe=False)
    raw = (dev.hardware.get("raw") or {}) if dev.hardware else {}

    machine = [(t["manufacturer"], clean_manufacturer(dev.manufacturer) or "–"),
               (t["model"], dev.model or dev.product_name or "–"),
               (t["type"], t["chassis"].get(dev.chassis or "", dev.chassis or "–")),
               (t["serial"], dev.serial or "–")]

    specs = [(t["cpu"], dev.cpu or "–"), (t["ram"], _ram(dev, t)), (t["storage"], _storage(dev)), (t["gpu"], dev.gpu or "–")]
    if dev.screen:
        specs.append((t["screen"], dev.screen))
    net = [c.model for c in dev.components if c.kind in ("nic", "wlan") and c.model]
    if net:
        specs.append((t["network"], "\n".join(net)))
    if raw.get("bluetooth") is not None:
        specs.append(("Bluetooth", t["yes"] if raw["bluetooth"] else t["no"]))
    if raw.get("webcam") is not None:
        specs.append((t["webcam"], t["yes"] if raw["webcam"] else t["no"]))
    if dev.has_tpm2 is not None:
        specs.append(("TPM 2.0", t["yes"] if dev.has_tpm2 else t["no"]))
    if dev.secure_boot is not None:
        specs.append((t["secure_boot"], t["yes"] if dev.secure_boot else t["no"]))
    os_line = _os(dev, t)
    if os_line:
        specs.append((t["os"], os_line))

    condition = []
    if dev.grade:
        condition.append((t["grade"], f"{dev.grade}, {t['grade_text'][dev.grade]}"))
    if dev.battery_health is not None:
        condition.append((t["battery"], t["battery_value"].format(percent=dev.battery_health)))
    v = s["verdict"]
    if v == "pass":
        line = t["verdict"]["pass"]
    elif v == "watch":
        line = (t["verdict"]["watch"] if s["watch"] == 1 else t["verdict"]["watch_pl"]).format(n=s["watch"])
    elif v == "fail":
        line = (t["verdict"]["fail"] if s["failed"] == 1 else t["verdict"]["fail_pl"]).format(n=s["failed"])
    else:
        line = t["verdict"]["untested"]
    tested = [t["checks"][c["key"]] for c in s["checks"] if c["result"] != "untested"]
    if tested:
        line += f" ({', '.join(dict.fromkeys(tested))})"
    condition.append((t["checked"], f"{s['checked_at']:%Y-%m-%d}"))
    condition.append((t["result"], line))
    remarks = [(t["checks"][c["key"]], _remark(c, t)) for c in s["checks"] if c["result"] in ("watch", "fail")]
    if settings.warranty_text:
        condition.append((t["warranty"], settings.warranty_text))

    return {"t": t, "machine": machine, "specs": specs, "condition": condition, "remarks": remarks, "summary": s}


def _remark(c: dict, t: dict) -> str:
    d, key = c["detail"], c["key"]
    mark = t["mark"]["fail"] if c["result"] == "fail" else ""   # a watch needs no label; the heading says "remark"
    if key == "battery":
        return _p(mark) + t["d"]["battery"].format(percent=d["percent"], ok=d["ok_from"])
    if key == "drive":
        what = t["d"]["drive_fail"] if d.get("smart_failed") else t["d"]["drive_bad"] if d.get("bad_sectors") else t["d"]["drive_wear"].format(wear=d.get("wear"))
        return (_p(mark) + f"{d.get('model') or ''} {what}").strip()
    if key == "memory":
        return _p(mark) + t["d"]["memory_fail"]
    if key == "processor":
        return _p(mark) + (t["d"]["processor"].format(peak_c=d["peak_c"]) if d.get("peak_c") is not None else "") + (t["d"]["throttle"].format(throttle_pct=d["throttle_pct"]) if d.get("throttle_pct") else "")
    if key == "wifi":
        return _p(mark) + t["d"]["wifi_none"]
    if key == "tpm":
        return _p(mark) + t["d"]["tpm_no"]
    return _p(mark) + t["d"]["hand"] + (f": {d['note']}" if d.get("note") else "")


def _p(mark: str) -> str:
    return f"{mark}: " if mark else ""


class _Sheet(FPDF):
    def __init__(self, t: dict, dev: Device):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.t, self.dev = t, dev
        self.set_margins(18, 18, 18)
        self.set_auto_page_break(auto=True, margin=18)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(90, 90, 90)
        parts = [settings.company_name, settings.company_address, settings.support_url.replace("https://", "").replace("http://", "")]
        self.cell(0, 5, _s("   ".join(p for p in parts if p)))

    def rows(self, rows, col=42):
        for k, v in rows:
            if self.get_y() > 262:
                self.add_page()
            self.set_font("Helvetica", "", 9.5); self.set_text_color(90, 90, 90); self.cell(col, 5.5, _s(k))
            self.set_text_color(0, 0, 0); self.multi_cell(0, 5.5, _s(v), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def heading(self, text):
        if self.get_y() > 250:
            self.add_page()
        self.ln(4); self.set_font("Helvetica", "B", 10.5); self.cell(0, 6, _s(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(0, 0, 0); self.line(18, self.get_y(), 192, self.get_y()); self.ln(1.5)


def build_pdf(dev: Device, lang: str | None = None) -> bytes:
    f = facts(dev, lang or settings.report_language)
    t = f["t"]
    doc = _Sheet(t, dev)
    doc.add_page()
    doc.set_font("Helvetica", "", 9); doc.set_text_color(90, 90, 90)
    doc.cell(0, 5, _s(settings.company_name), new_x=XPos.LMARGIN, new_y=YPos.NEXT); doc.set_text_color(0, 0, 0)
    doc.set_font("Helvetica", "B", 18); doc.cell(0, 10, _s(t["datasheet"]), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    doc.set_font("Helvetica", "", 12); doc.cell(0, 7, _s(dev.title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if dev.report_url:   # QR to this very page in the top right corner
        buf = io.BytesIO(); segno.make(dev.report_url, error="m").save(buf, kind="png", scale=3, border=0); buf.seek(0)
        doc.image(buf, x=170, y=16, w=22)
        doc.set_font("Helvetica", "", 7); doc.set_text_color(90, 90, 90); doc.set_xy(165, 39)
        doc.cell(32, 4, _s(dev.asset_tag), align="C"); doc.set_text_color(0, 0, 0); doc.set_xy(18, doc.get_y())
    doc.ln(4)
    doc.heading(t["machine"]); doc.rows(f["machine"])
    doc.heading(t["specs"]); doc.rows(f["specs"])
    doc.heading(t["condition"]); doc.rows(f["condition"])
    if f["remarks"]:
        doc.heading(t["col_note"]); doc.rows(f["remarks"])
    if dev.report_url:
        doc.ln(5); doc.set_font("Helvetica", "", 8.5); doc.set_text_color(90, 90, 90)
        doc.multi_cell(0, 4.5, _s(f"{t['online']}: {dev.report_url}"), align="L")
    return bytes(doc.output())
