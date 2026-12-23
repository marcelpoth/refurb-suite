"""Condition report: one PDF per machine with specs, data-erasure proof, test results, photos and history.

Meant for two readers: a buyer who wants to know what they get, and anyone who later claims the machine was
delivered broken. Every attached certificate is listed with its SHA-256, the generated report is stored under
data/reports/ and its own SHA-256 is written into the device history, so a copy can be proven unchanged.
"""
from __future__ import annotations

import hashlib
import io
from datetime import datetime
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from pypdf import PdfReader, PdfWriter
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Device, StatusEvent, utcnow
from . import grading, impact
from .devices import clean_manufacturer, short_cpu
from .verdict import nist_level

T = {
    "sv": {
        "title": "Tillståndsrapport", "report_id": "Rapport-ID", "generated": "Skapad", "asset": "Inventarienummer",
        "machine": "Maskin", "manufacturer": "Tillverkare", "model": "Modell", "serial": "Serienummer", "type": "Typ",
        "cpu": "Processor", "ram": "Minne", "storage": "Lagring", "gpu": "Grafik", "screen": "Skärm",
        "battery": "Batterihälsa", "tpm": "TPM 2.0", "win11": "Windows 11-kompatibel", "grade": "Skick (grad)",
        "status": "Status", "windows": "Windows", "yes": "Ja", "no": "Nej", "unknown": "Okänt",
        "components": "Komponenter", "kind": "Typ", "component": "Komponent", "size": "Storlek", "health": "Hälsa",
        "erasure": "Dataradering", "erasure_intro": "Alla lagringsenheter har raderats, antingen med enhetens eget raderingskommando "
                                                    "(NVMe Sanitize / ATA Secure Erase, NIST SP 800-88 \"Purge\") eller genom överskrivning med nwipe (ShredOS, "
                                                    "\"Clear\"). Raderingsintygen bifogas i sin helhet som bilaga. SHA-256 anges för varje bifogad fil.",
        "disk": "Disk", "method": "Metod", "verify": "Verifiering", "date": "Datum", "result": "Resultat", "certificate": "Certifikat",
        "erased": "RADERAD", "not_erased": "EJ RADERAD", "no_erasure": "Inga raderingscertifikat finns registrerade för denna maskin.",
        "tests": "Tester", "burnin": "Belastningstest (burn-in)", "functional": "Funktionstest", "duration": "Längd",
        "peak_temp": "Högsta temperatur", "throttle": "Strypning", "disks_speed": "Diskhastighet (läs/skriv)",
        "problems": "Problem", "none": "inga", "pass": "GODKÄND", "fail": "UNDERKÄND", "step": "Moment", "note": "Anteckning",
        "no_tests": "Inga tester registrerade.", "windows_install": "Windows-installation", "edition": "Utgåva",
        "activation": "Aktivering", "installed": "Installerad", "photos": "Foton", "no_photos": "Inga foton.",
        "notes": "Anteckningar", "history": "Historik", "actor": "Av", "integrity": "Äkthet",
        "integrity_text": "Denna rapport genererades automatiskt av {company} ur verkstadens inventariesystem. "
                          "Rapportens egen SHA-256 registreras i maskinens historik vid skapandet; en kopia kan därmed kontrolleras mot originalet.",
        "appendix": "Bilaga: raderingscertifikat", "page": "Sida", "of": "av", "hours": "h", "min": "min",
        "impact": "Utsläpp som undviks", "impact_text": "ca {saved} kg CO2e jämfört med en nytillverkad dator ({refurb} mot {new} kg; {source})",
        "public": "Publik rapport",
        "chassis": {"laptop": "Bärbar dator", "desktop": "Stationär dator", "all-in-one": "Allt-i-ett", "mini": "Minidator",
                    "tablet": "Surfplatta", "server": "Server"},
        "kinds": {"disk": "Disk", "ram": "Minne", "cpu": "Processor", "gpu": "Grafik", "battery": "Batteri", "nic": "Nätverk",
                  "wlan": "Trådlöst", "display": "Skärm"},
        "steps": {"screen": "Skärm", "video_out": "Bildutgångar", "keyboard": "Tangentbord", "touchpad": "Styrplatta/mus",
                  "webcam": "Webbkamera", "microphone": "Mikrofon", "speakers": "Högtalare/ljud", "ports": "USB och portar",
                  "charging": "Laddare och batteri", "wireless": "Wi-Fi och Bluetooth", "power": "Ström, fläktar, ljud",
                  "cosmetic": "Kosmetik"},
    },
    "en": {
        "title": "Condition report", "report_id": "Report ID", "generated": "Generated", "asset": "Asset tag",
        "machine": "Machine", "manufacturer": "Manufacturer", "model": "Model", "serial": "Serial number", "type": "Type",
        "cpu": "Processor", "ram": "Memory", "storage": "Storage", "gpu": "Graphics", "screen": "Screen",
        "battery": "Battery health", "tpm": "TPM 2.0", "win11": "Windows 11 capable", "grade": "Grade",
        "status": "Status", "windows": "Windows", "yes": "Yes", "no": "No", "unknown": "Unknown",
        "components": "Components", "kind": "Kind", "component": "Component", "size": "Size", "health": "Health",
        "erasure": "Data erasure", "erasure_intro": "All storage devices were erased, either with the drive's own erase command (NVMe Sanitize / "
                                                    "ATA Secure Erase, NIST SP 800-88 \"Purge\") or by overwriting with nwipe (ShredOS, \"Clear\"). The erasure "
                                                    "certificates are attached in full as an appendix. The SHA-256 of every attached file is listed.",
        "disk": "Disk", "method": "Method", "verify": "Verification", "date": "Date", "result": "Result", "certificate": "Certificate",
        "erased": "ERASED", "not_erased": "NOT ERASED", "no_erasure": "No erasure certificates are recorded for this machine.",
        "tests": "Tests", "burnin": "Burn-in (stress test)", "functional": "Functional test", "duration": "Duration",
        "peak_temp": "Peak temperature", "throttle": "Throttling", "disks_speed": "Disk speed (read/write)",
        "problems": "Problems", "none": "none", "pass": "PASS", "fail": "FAIL", "step": "Step", "note": "Note",
        "no_tests": "No tests recorded.", "windows_install": "Windows installation", "edition": "Edition",
        "activation": "Activation", "installed": "Installed", "photos": "Photos", "no_photos": "No photos.",
        "notes": "Notes", "history": "History", "actor": "By", "integrity": "Authenticity",
        "integrity_text": "This report was generated automatically by {company} from the workshop inventory system. "
                          "The report's own SHA-256 is recorded in the machine's history when it is created, so a copy can be checked against the original.",
        "appendix": "Appendix: erasure certificates", "page": "Page", "of": "of", "hours": "h", "min": "min",
        "impact": "Emissions avoided", "impact_text": "about {saved} kg CO2e compared with a newly made computer ({refurb} vs {new} kg; {source})",
        "public": "Public report",
        "chassis": {"laptop": "Laptop", "desktop": "Desktop", "all-in-one": "All-in-one", "mini": "Mini PC", "tablet": "Tablet", "server": "Server"},
        "kinds": {"disk": "Disk", "ram": "Memory", "cpu": "Processor", "gpu": "Graphics", "battery": "Battery", "nic": "Ethernet",
                  "wlan": "Wireless", "display": "Display"},
        "steps": {"screen": "Screen", "video_out": "Video outputs", "keyboard": "Keyboard", "touchpad": "Touchpad / mouse",
                  "webcam": "Webcam", "microphone": "Microphone", "speakers": "Speakers / audio", "ports": "USB and ports",
                  "charging": "Charger and battery", "wireless": "Wi-Fi and Bluetooth", "power": "Power, fans, noise",
                  "cosmetic": "Cosmetics"},
    },
}


def _s(v) -> str:
    """Core PDF fonts are Latin-1: replace what they cannot show."""
    return str(v if v is not None else "").encode("latin-1", "replace").decode("latin-1")


def _dt(v: datetime | None) -> str:
    return v.strftime("%Y-%m-%d %H:%M") if v else "-"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


class _Doc(FPDF):
    def __init__(self, t: dict, dev: Device, report_id: str):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.t, self.dev, self.report_id = t, dev, report_id
        self.set_margins(15, 18, 15)
        self.set_auto_page_break(auto=True, margin=18)
        self.alias_nb_pages()

    def header(self):
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(27, 67, 50)
        self.cell(0, 6, _s(f"{settings.company_name}  |  {self.t['title']}  |  {self.dev.asset_tag}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_draw_color(27, 67, 50)
        self.line(15, 24, 195, 24)
        self.set_text_color(0, 0, 0)
        self.ln(4)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(110, 110, 110)
        left = _s(f"{self.t['report_id']} {self.report_id}   {settings.support_url}")
        self.cell(120, 5, left)
        self.cell(0, 5, _s(f"{self.t['page']} {self.page_no()} {self.t['of']} {{nb}}"), align="R")
        self.set_text_color(0, 0, 0)

    # ---- helpers
    def h1(self, text):
        self.set_font("Helvetica", "B", 20); self.cell(0, 10, _s(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT); self.ln(1)

    def h2(self, text):
        if self.get_y() > 250:
            self.add_page()
        self.ln(3); self.set_font("Helvetica", "B", 13); self.set_text_color(27, 67, 50)
        self.cell(0, 8, _s(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT); self.set_text_color(0, 0, 0)
        self.set_draw_color(200, 200, 200); self.line(self.get_x(), self.get_y(), 195, self.get_y()); self.ln(2)

    def para(self, text, size=9.5):
        self.set_font("Helvetica", "", size); self.multi_cell(0, 5, _s(text), align="L"); self.ln(1)

    def kv(self, rows: list[tuple[str, str]], col=48):
        self.set_font("Helvetica", "", 9.5)
        for k, v in rows:
            self.set_font("Helvetica", "B", 9.5); self.cell(col, 5.5, _s(k))
            self.set_font("Helvetica", "", 9.5); self.multi_cell(0, 5.5, _s(v), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def table(self, headers: list[str], rows: list[list[str]], widths: list[float], size=8.5):
        if self.get_y() > 255:  # never leave a header alone at the bottom of a page
            self.add_page()
        self.set_font("Helvetica", "B", size); self.set_fill_color(235, 240, 237)
        for h, w in zip(headers, widths):
            self.cell(w, 6, _s(h), border="B", fill=True)
        self.ln(6)
        self.set_font("Helvetica", "", size)
        for row in rows:
            if self.get_y() > 265:
                self.add_page()
                self.set_font("Helvetica", "B", size)
                for h, w in zip(headers, widths):
                    self.cell(w, 6, _s(h), border="B", fill=True)
                self.ln(6); self.set_font("Helvetica", "", size)
            # row height from the tallest wrapped cell
            lines = max(len(self.multi_cell(w, 4.5, _s(c), dry_run=True, output="LINES")) or 1 for c, w in zip(row, widths))
            h = 4.5 * lines + 1
            x, y = self.get_x(), self.get_y()
            for c, w in zip(row, widths):
                self.multi_cell(w, 4.5, _s(c), border=0, align="L", new_x=XPos.RIGHT, new_y=YPos.TOP, max_line_height=4.5)
                self.set_xy(self.get_x(), y)
            self.set_xy(x, y + h)
            self.set_draw_color(225, 225, 225); self.line(x, y + h - 0.5, x + sum(widths), y + h - 0.5)
        self.ln(2)


def _yes(t, v) -> str:
    return t["unknown"] if v is None else (t["yes"] if v else t["no"])


def build(db: Session, dev: Device, lang: str | None = None, actor: str = "ui") -> tuple[bytes, str, Path]:
    """Render the report, append the erasure certificates, store it and note its hash in the history."""
    t = T.get(lang or settings.report_language, T["sv"])
    now = utcnow()
    report_id = f"{dev.asset_tag}-{now.strftime('%Y%m%d-%H%M%S')}"
    reasons = grading.refresh_suggestion(dev)
    doc = _Doc(t, dev, report_id)
    doc.add_page()

    # ---- title block
    doc.h1(t["title"])
    doc.set_font("Helvetica", "", 10)
    doc.cell(0, 6, _s(f"{t['asset']}: {dev.asset_tag}    {t['report_id']}: {report_id}    {t['generated']}: {_dt(now)} UTC"),
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    doc.cell(0, 6, _s(f"{settings.company_name}" + (f", {settings.company_address}" if settings.company_address else "")
                      + (f"  {settings.company_phone}" if settings.company_phone else "")), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # ---- machine
    doc.h2(t["machine"])
    ram = f"{dev.ram_total_mb // 1024} GB" if dev.ram_total_mb else "-"
    grade = dev.grade or (f"{dev.grade_suggested} *" if dev.grade_suggested else "-")
    rows = [
        (t["manufacturer"], clean_manufacturer(dev.manufacturer) or "-"), (t["model"], dev.model or dev.product_name or "-"),
        (t["serial"], dev.serial or "-"), (t["type"], t["chassis"].get(dev.chassis or "", dev.chassis or "-")),
        (t["cpu"], dev.cpu or "-"), (t["ram"], ram), (t["storage"], dev.storage_summary or "-"), (t["gpu"], dev.gpu or "-"),
    ]
    if dev.screen:
        rows.append((t["screen"], dev.screen))
    if dev.battery_health is not None:
        rows.append((t["battery"], f"{dev.battery_health} %"))
    rows += [(t["tpm"], _yes(t, dev.has_tpm2)), (t["win11"], _yes(t, dev.win11_capable)), (t["grade"], grade),
             (t["status"], dev.status.replace("_", " "))]
    if dev.windows_installed_at:
        rows.append((t["windows"], f"Windows 11 {dev.windows_edition or ''}, {t['installed'].lower()} {_dt(dev.windows_installed_at)}"
                                   + (f", {t['activation'].lower()}: {dev.windows_activation}" if dev.windows_activation else "")))
    est = impact.estimate(dev.chassis)
    rows.append((t["impact"], t["impact_text"].format(saved=est["saved_kg"], refurb=est["refurbished_kg"], new=est["new_kg"], source=est["source"])))
    if dev.report_url:
        rows.append((t["public"], dev.report_url))
    doc.kv(rows)
    if not dev.grade and reasons:
        doc.set_font("Helvetica", "I", 8.5); doc.multi_cell(0, 4.5, _s("* " + "; ".join(reasons)), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT); doc.ln(1)

    # ---- components
    comps = [c for c in dev.components if c.kind in ("disk", "ram", "battery", "cpu", "gpu", "wlan", "nic", "display")]
    if comps:
        doc.h2(t["components"])
        rows = []
        for c in comps:
            h = c.health or {}
            bits = []
            if "smart_passed" in h:
                bits.append("SMART " + (t["pass"] if h.get("smart_passed") else t["fail"]))
            for k, fmt in (("percent_used", "{} % wear"), ("power_on_hours", "{} h"), ("reallocated", "{} realloc."),
                           ("temperature_c", "{} C"), ("health_percent", "{} %"), ("cycle_count", "{} cycles")):
                if h.get(k) is not None:
                    bits.append(fmt.format(h[k]))
            rows.append([t["kinds"].get(c.kind, c.kind), f"{c.vendor or ''} {c.model or ''}".strip(), c.serial or "", c.size_human, "\n".join(bits)])
        doc.table([t["kind"], t["component"], t["serial"], t["size"], t["health"]], rows, [22, 62, 40, 18, 38])

    # ---- erasure
    doc.h2(t["erasure"])
    disks = dev.disks
    certs: list[Path] = []
    if any(c.wipes for c in disks) or dev.wipes:
        doc.para(t["erasure_intro"])
        rows = []
        seen: set[int] = set()

        def files_of(recs):
            out = []
            for w in recs:
                for p in (w.pdf_path, w.log_path):
                    if p and Path(p).exists() and Path(p) not in out:
                        out.append(Path(p))
            return sorted(out, key=lambda p: (p.suffix.lower() != ".pdf", p.name))  # certificates first, logs after

        def row_for(label, recs):
            seen.update(w.id for w in recs)
            ok = [w for w in recs if w.status == "success"]
            best = sorted(ok or recs, key=lambda w: (bool(w.method), w.finished_at or w.created_at))[-1] if recs else None
            files = files_of(recs)
            certs.extend(f for f in files if f not in certs)
            method = "-"
            if best and best.method:
                level = nist_level(best.method)
                method = best.method + (f"\nNIST {level}" if level else "")
            return [label, method, (best.verify or "-") if best else "-",
                    _dt(best.finished_at or best.created_at) if best else "-",
                    t["erased"] if ok else t["not_erased"], "\n".join(f.name for f in files)]

        for c in disks:
            rows.append(row_for(f"{c.model or ''}\n{c.serial or ''}", list(c.wipes)))
        loose = [w for w in dev.wipes if w.id not in seen]  # certificates for a drive no longer in the machine
        by_serial: dict[str, list] = {}
        for w in loose:
            by_serial.setdefault(w.drive_serial or f"#{w.id}", []).append(w)
        for serial, recs in by_serial.items():
            rows.append(row_for(f"{recs[0].drive_model or ''}\n{serial}", recs))
        doc.table([t["disk"], t["method"], t["verify"], t["date"], t["result"], t["certificate"]], rows, [44, 22, 16, 26, 18, 54], size=7.5)
        if certs:
            doc.set_font("Helvetica", "", 7.5)
            for p in certs:
                doc.multi_cell(0, 4, _s(f"SHA-256 {p.name}: {_sha256(p)}"), align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            doc.ln(1)
    else:
        doc.para(t["no_erasure"])

    # ---- tests
    doc.h2(t["tests"])
    tests = sorted(dev.tests, key=lambda x: x.created_at)
    burn = [x for x in tests if x.kind == "burnin"]
    func = [x for x in tests if x.kind == "functional"]
    win = [x for x in tests if x.kind.startswith("windows_")]
    if not tests:
        doc.para(t["no_tests"])
    for r in burn[-1:]:
        res = r.results or {}
        doc.set_font("Helvetica", "B", 10); doc.cell(0, 6, _s(f"{t['burnin']}: {t['pass'] if r.status == 'pass' else t['fail']}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        dur = ""
        if r.started_at and r.finished_at:
            m = int((r.finished_at - r.started_at).total_seconds() // 60); dur = f"{m} {t['min']}"
        speeds = ", ".join(f"{k}: {v.get('read_MBps', '?')}/{v.get('write_MBps', '?')} MB/s" for k, v in (res.get("disk") or {}).items() if isinstance(v, dict))
        doc.kv([(t["date"], _dt(r.finished_at or r.created_at)), (t["duration"], dur or "-"),
                (t["peak_temp"], f"{res['peak_temp_c']} C" if res.get("peak_temp_c") is not None else "-"),
                (t["throttle"], f"{res['throttle_pct']} %" if res.get("throttle_pct") is not None else "-"),
                (t["disks_speed"], speeds or "-"), (t["problems"], "; ".join(res.get("problems") or []) or t["none"])])
        if r.summary:
            doc.para(r.summary, 8.5)
    for r in func[-1:]:
        res = r.results or {}
        doc.set_font("Helvetica", "B", 10); doc.cell(0, 6, _s(f"{t['functional']}: {t['pass'] if r.status == 'pass' else t['fail']}   {_dt(r.finished_at or r.created_at)}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        rows = []
        for k, v in res.items():
            if isinstance(v, dict) and "result" in v:
                rows.append([t["steps"].get(k, k), t["pass"] if v.get("result") == "pass" else (t["fail"] if v.get("result") == "fail" else "-"), v.get("note") or ""])
        if rows:
            doc.table([t["step"], t["result"], t["note"]], rows, [45, 25, 110])
    if win:
        doc.set_font("Helvetica", "B", 10); doc.cell(0, 6, _s(t["windows_install"]), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        doc.table([t["date"], t["step"], t["result"]], [[_dt(x.finished_at or x.created_at), x.kind.replace("windows_", ""), x.summary or x.status] for x in win],
                  [35, 45, 100])

    # ---- photos
    photos = [p for p in dev.photos if (settings.photos_dir / p.path).exists()]
    doc.h2(t["photos"])
    if not photos:
        doc.para(t["no_photos"])
    else:
        from PIL import Image, ImageOps
        w, gap = 85, 10
        for i, p in enumerate(photos[:12]):
            if i % 2 == 0:
                if doc.get_y() > 195:
                    doc.add_page()
                y = doc.get_y()
            x = 15 + (i % 2) * (w + gap)
            try:
                img = ImageOps.exif_transpose(Image.open(settings.photos_dir / p.path)).convert("RGB")
                img.thumbnail((1200, 1200))
                buf = io.BytesIO(); img.save(buf, "JPEG", quality=82); buf.seek(0)
                ratio = img.height / img.width
                h = min(w * ratio, 70)
                doc.image(buf, x=x, y=y, w=w if h < 70 else 70 / ratio, h=h)
            except Exception:  # unreadable file: skip the picture, keep the caption
                h = 10
            doc.set_xy(x, y + h + 1); doc.set_font("Helvetica", "", 8)
            doc.cell(w, 4, _s((p.caption or "") + f"  ({_dt(p.created_at)})"))
            if i % 2 == 1 or i == len(photos[:12]) - 1:
                doc.set_xy(15, y + 70 + 8)

    # ---- notes + history
    if dev.notes:
        doc.h2(t["notes"]); doc.para(dev.notes)
    doc.h2(t["history"])
    events = sorted(dev.events, key=lambda e: e.at)
    doc.table([t["date"], t["status"], t["actor"], t["note"]], [[_dt(e.at), e.to_status.replace("_", " "), e.actor or "", e.note or ""] for e in events],
              [30, 28, 22, 100], size=8)
    doc.h2(t["integrity"])
    doc.para(t["integrity_text"].format(company=settings.company_name), 8.5)

    main = bytes(doc.output())
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(main)))
    appended = 0
    for p in certs:
        if p.suffix.lower() != ".pdf":
            continue
        try:
            writer.append(PdfReader(str(p)))
            appended += 1
        except Exception:
            continue  # a damaged certificate stays listed by hash but is not embedded
    out = io.BytesIO(); writer.write(out); data = out.getvalue()

    reports = settings.data_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f"{report_id}.pdf"
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    db.add(StatusEvent(device_id=dev.id, from_status=dev.status, to_status=dev.status, actor=actor,
                       note=f"Condition report {report_id} ({len(data) // 1024} KB, {appended} certificate(s) appended) sha256 {digest}"))
    db.commit()
    return data, report_id, path
