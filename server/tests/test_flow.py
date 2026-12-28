"""End-to-end: book in, wipe certificate, inventory, tests, deploy plan, UI pages."""
from .conftest import SAMPLE_INVENTORY, SAMPLE_NWIPE_LOG


def test_health(client):
    assert client.get("/api/health").json()["ok"] is True


def test_agent_token_required(client):
    r = client.post("/api/ingest/inventory", json=SAMPLE_INVENTORY, headers={"X-Agent-Token": "wrong"})
    assert r.status_code == 401


def test_inventory_creates_device_and_wipe_matches(client):
    # 1. the agent reports a machine nobody has booked in yet
    r = client.post("/api/ingest/inventory", json=SAMPLE_INVENTORY)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] is True
    tag = body["asset_tag"]
    assert tag.startswith("YL-")
    dev = client.get(f"/api/devices/{tag}").json()
    assert dev["status"] == "inventoried"
    assert dev["oem_key_present"] is True
    assert dev["windows_plan"] == "oem"
    assert dev["battery_health"] == 82
    assert dev["grade_suggested"] == "B"  # battery 82 % is under the A threshold of 85
    assert dev["storage_summary"].startswith("256 GB")
    assert len([c for c in dev["components"] if c["kind"] == "disk"]) == 1

    # 2. ShredOS post-wipe hook uploads a log for that drive
    r = client.put("/api/ingest/wipe-file", content=SAMPLE_NWIPE_LOG.encode(),
                   headers={"X-Filename": "nwipe_log.txt", "X-System-Serial": "5CG1234ABC"})
    assert r.status_code == 200, r.text
    rec = r.json()["records"][0]
    assert rec["status"] == "success"
    assert rec["drive_serial"] == "S4ELNX0M123456"
    assert rec["matched_device"] == tag
    dev = client.get(f"/api/devices/{tag}").json()
    assert dev["wipes"][0]["status"] == "success"
    assert dev["wipes"][0]["method"] if "method" in dev["wipes"][0] else True

    # 3. burn-in and functional tests pass -> tested
    r = client.post("/api/ingest/test", json={"serial": "5CG1234ABC", "kind": "burnin", "status": "pass",
                                               "summary": "30 min, max 81 C", "results": {"max_temp_c": 81}})
    assert r.status_code == 200
    assert r.json()["status"] == "wiped"  # a wiped, inventoried machine stays wiped until both tests pass
    r = client.post("/api/ingest/test", json={"asset_tag": tag, "kind": "functional", "status": "pass",
                                               "results": {"screen": {"result": "pass"}, "keyboard": {"result": "pass"}}})
    assert r.json()["status"] == "tested"

    # 4. WinPE asks for a plan
    r = client.get("/api/deploy/plan", params={"serial": "5CG1234ABC"})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["proceed"] is True
    assert plan["plan"] == "oem"
    assert plan["product_key"] is None  # OEM machines activate from firmware
    assert plan["hostname"] == "*"  # vanilla: Windows picks its own name
    assert plan["driver_folder"] == "HP/HP_EliteBook_840_G6"

    # 5. audit script reports sealed
    r = client.post("/api/ingest/windows", json={"serial": "5CG1234ABC", "stage": "sealed", "edition": "Pro",
                                                  "activation": "Licensed", "details": {"updates": 12}})
    assert r.json()["status"] == "os_installed"

    # 6. UI pages render
    for path in ("/", f"/devices/{tag}", f"/devices/{tag}/label", "/wipes", "/lots", "/scan", f"/test/{tag}", "/labels?tags=" + tag):
        r = client.get(path)
        assert r.status_code == 200, path
    assert tag in client.get("/").text
    assert client.get(f"/go?tag={tag}", follow_redirects=False).status_code == 303


def test_failed_functional_marks_needs_repair(client):
    r = client.post("/api/devices", json={"manufacturer": "Lenovo", "model": "T480", "serial": "PF1ABC"})
    tag = r.json()["asset_tag"]
    r = client.post("/api/ingest/test", json={"asset_tag": tag, "kind": "functional", "status": "fail",
                                               "summary": "Failed: Keyboard", "results": {"keyboard": {"result": "fail"}}})
    assert r.json()["status"] == "needs_repair"
    plan = client.get("/api/deploy/plan", params={"asset_tag": tag}).json()
    assert plan["proceed"] is False


def test_unmatched_wipe_can_be_linked(client):
    log = SAMPLE_NWIPE_LOG.replace("S4ELNX0M123456", "UNKNOWNSERIAL1")
    r = client.put("/api/ingest/wipe-file", content=log.encode(), headers={"X-Filename": "x.txt"})
    rec = r.json()["records"][0]
    assert rec["matched_device"] is None
    assert any(w["id"] == rec["id"] for w in client.get("/api/wipes/unmatched").json())
    tag = client.post("/api/devices", json={"model": "Orphan"}).json()["asset_tag"]
    r = client.post(f"/api/wipes/{rec['id']}/link", params={"asset_tag": tag})
    assert r.json()["ok"] is True
    assert client.get(f"/api/devices/{tag}").json()["wipes"][0]["drive_serial"] == "UNKNOWNSERIAL1"


def test_tag_normalisation(client):
    tag = client.post("/api/devices", json={"asset_tag": "yl-7"}).json()["asset_tag"]
    assert tag == "YL-00007"
    assert client.get("/api/devices/7").status_code == 200
    assert client.get("/api/devices/YL00007").status_code == 200


def test_bulk_intake_ui(client):
    r = client.post("/devices/new", data={"count": "3", "lot": "lot-x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/labels?tags=")
    assert len(client.get("/api/devices", params={"lot": "lot-x"}).json()) == 3


def test_pipeline_sequence(client):
    import copy

    # The menu starts a plan for a machine the server has never seen
    r = client.get("/api/boot/start", params={"serial": "PIPE-1", "plan": "standard"})
    assert r.status_code == 200 and "set plan_stage inventory" in r.text and "refurb_plan=1" in r.text
    assert "refurb_prewipe=1" in r.text   # a wipe follows: the agent may make the disks unbootable after the inventory
    assert "refurb_prewipe" not in client.get("/api/boot/start", params={"serial": "PIPE-T", "plan": "test_only"}).text
    # inventory stage: agent uploads, then reports the stage
    inv = copy.deepcopy(SAMPLE_INVENTORY); inv["serial"] = "PIPE-1"; inv["asset_tag"] = None
    inv["components"][0]["serial"] = "PIPE1DISK0001"   # its own disk, so the certificate below cannot link elsewhere
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    r = client.post("/api/plan/advance", json={"serial": "PIPE-1", "stage": "inventory", "ok": True,
                                               "note": "next boot armed to Boot0003 UEFI: IP4 Intel(R) Ethernet"}).json()
    assert r == {"next": "reboot", "stage": "hwwipe", "state": "active"}
    # the agent's note about the one-shot network boot is kept and shown on the device page
    assert client.get(f"/api/devices/{tag}").json()["plan"]["note"] == "Inventory: next boot armed to Boot0003 UEFI: IP4 Intel(R) Ethernet"
    assert "next boot armed to Boot0003" in client.get(f"/devices/{tag}").text
    # next boot runs the drive's own erase command; here it could not (frozen drive), so ShredOS follows
    assert "set plan_stage hwwipe" in client.get("/api/boot/next", params={"serial": "PIPE-1"}).text
    r = client.post("/api/plan/advance", json={"serial": "PIPE-1", "stage": "hwwipe", "ok": True, "note": "nvme0n1: frozen, left for ShredOS"}).json()
    assert r == {"next": "reboot", "stage": "wipe", "state": "active"}
    assert "set plan_stage shredos_plan" in client.get("/api/boot/next", params={"serial": "PIPE-1"}).text
    # a stage reported out of order does not move the plan
    assert client.post("/api/plan/advance", json={"serial": "PIPE-1", "stage": "burnin", "ok": True}).json()["stage"] == "wipe"
    # the wipe stage only counts once every disk has a successful certificate: the hook uploads them first
    client.put("/api/ingest/wipe-file", content=SAMPLE_NWIPE_LOG.replace("S4ELNX0M123456", "PIPE1DISK0001").encode(),
               headers={"X-Filename": "nwipe_log_pipe1.txt", "X-System-Serial": "PIPE-1"})
    r = client.post("/api/plan/advance", json={"serial": "PIPE-1", "stage": "wipe", "ok": True}).json()
    assert r["next"] == "reboot" and r["stage"] == "burnin"
    assert "set plan_stage burnin" in client.get("/api/boot/next", params={"serial": "PIPE-1"}).text
    # burn-in fails: plan halts, machine powers off, next boot shows the menu
    r = client.post("/api/plan/advance", json={"serial": "PIPE-1", "stage": "burnin", "ok": False, "reason": "2 memory errors"}).json()
    assert r["next"] == "poweroff" and r["state"] == "halted" and "memory errors" in r["reason"]
    assert client.get("/api/boot/next", params={"serial": "PIPE-1"}).text.strip() == "#!ipxe\nexit"
    plan = client.get(f"/api/devices/{tag}").json()["plan"]
    assert plan["state"] == "halted" and [s["state"] for s in plan["steps"]] == ["done", "done", "done", "pending", "pending"]
    # queue again from the web app, cancel from the menu
    assert client.post(f"/api/devices/{tag}/plan", params={"plan": "test_only"}).json()["current"] == "inventory"
    assert "cancelled" in client.get("/api/boot/cancel", params={"serial": "PIPE-1"}).text
    assert client.get(f"/api/devices/{tag}").json()["plan"] is None
    # unknown machine, no plan: plain exit
    assert client.get("/api/boot/next", params={"serial": "NOBODY"}).text.strip() == "#!ipxe\nexit"
    assert client.get(f"/devices/{tag}").status_code == 200


def test_condition_report_pdf(client):
    import copy
    import io
    from fpdf import FPDF
    from pypdf import PdfReader
    inv = copy.deepcopy(SAMPLE_INVENTORY)
    inv.update(serial="REPORT1", asset_tag=None)
    inv["components"] = [{"kind": "disk", "model": "MZVLB256HAHQ", "serial": "S4ELNX0M123456", "size": 256060514304, "attributes": {"bus": "nvme"}}]
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    client.put("/api/ingest/wipe-file", content=SAMPLE_NWIPE_LOG.encode(), headers={"X-Filename": "nwipe_log_r.txt", "X-System-Serial": "REPORT1"})
    # a certificate PDF for the same drive: must be appended as an appendix
    pdf = FPDF(); pdf.add_page(); pdf.set_font("Helvetica", size=12); pdf.cell(0, 10, "Erasure Certificate S4ELNX0M123456")
    r = client.put("/api/ingest/wipe-file", content=bytes(pdf.output()), headers={"X-Filename": "nwipe_report_r.pdf", "X-System-Serial": "REPORT1"})
    assert r.status_code == 200
    client.post("/api/ingest/test", json={"serial": "REPORT1", "kind": "burnin", "status": "pass", "results": {"peak_temp_c": 70, "problems": []}})
    client.post("/api/ingest/test", json={"serial": "REPORT1", "kind": "functional", "status": "pass", "results": {"ports": {"result": "pass", "note": "ok"}}})
    r = client.get(f"/devices/{tag}/report.pdf?lang=en")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    reader = PdfReader(io.BytesIO(r.content))
    text = "".join(p.extract_text() for p in reader.pages)
    assert "Condition report" in text and "ERASED" in text and "SHA-256" in text
    assert "Erasure Certificate S4ELNX0M123456" in text  # appendix present
    ev = [e["note"] for e in client.get(f"/api/devices/{tag}").json()["events"] if e["note"].startswith("Condition report")][-1]
    assert "sha256" in ev and "1 certificate" in ev


def test_wipe_matches_disk_without_serial(client):
    """Dell RAID-on SATA: the agent sees model 'SAMSUNG SSD PM87' and no serial, nwipe prints the real serial."""
    import copy
    inv = copy.deepcopy(SAMPLE_INVENTORY)
    inv.update(serial="NOSER7060", asset_tag=None)
    inv["components"] = [{"kind": "disk", "model": "SAMSUNG SSD PM87", "serial": "", "size": 256060514304,
                          "slot": "sda", "attributes": {"bus": "sata", "type": "SSD"}}]
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    log = SAMPLE_NWIPE_LOG.replace("/dev/nvme0n1", "/dev/sda").replace("NVMe", "ATA") \
        .replace("MZVLB256HAHQ", "SAMSUNG SSD PM871b M.2 2280 256GB").replace("S4ELNX0M123456", "S3U0NX0M855682")
    r = client.put("/api/ingest/wipe-file", content=log.encode(),
                   headers={"X-Filename": "nwipe_log_7060.txt", "X-System-Serial": "NOSER7060"})
    assert r.status_code == 200, r.text
    dev = client.get(f"/api/devices/{tag}").json()
    disk = next(c for c in dev["components"] if c["kind"] == "disk")
    assert disk["serial"] == "S3U0NX0M855682"            # backfilled from the certificate
    assert disk["model"].startswith("SAMSUNG SSD PM871b")  # full name replaces the 16-char sysfs one
    assert dev["status"] == "wiped"
    page = client.get(f"/devices/{tag}").text
    assert "not wiped" not in page and ">wiped<" in page

    # a certificate that arrived while the machine was unknown, then linked by hand: same matching applies
    inv2 = copy.deepcopy(inv); inv2["serial"] = "NOSER7061"
    tag2 = client.post("/api/ingest/inventory", json=inv2).json()["asset_tag"]
    loose = log.replace("S3U0NX0M855682", "S3U0NX0M999999")
    rec = client.put("/api/ingest/wipe-file", content=loose.encode(), headers={"X-Filename": "nwipe_log_x.txt"}).json()["records"][0]
    r = client.post(f"/api/wipes/{rec['id']}/link", params={"asset_tag": tag2}).json()
    assert r["component_id"] is not None and r["status"] == "wiped"
    disk2 = next(c for c in client.get(f"/api/devices/{tag2}").json()["components"] if c["kind"] == "disk")
    assert disk2["serial"] == "S3U0NX0M999999"


def test_wipe_stage_halts_when_nothing_was_wiped(client):
    """ShredOS found no drive (RAID/VMD), uploaded only an empty log and said ok: the server halts instead of moving on."""
    import copy

    client.get("/api/boot/start", params={"serial": "NOWIPE-1", "plan": "standard"})
    inv = copy.deepcopy(SAMPLE_INVENTORY); inv["serial"] = "NOWIPE-1"; inv["asset_tag"] = None
    inv["components"][0]["serial"] = "NOWIPEDISK01"
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    assert client.post("/api/plan/advance", json={"serial": "NOWIPE-1", "stage": "inventory", "ok": True}).json()["stage"] == "hwwipe"
    assert client.post("/api/plan/advance", json={"serial": "NOWIPE-1", "stage": "hwwipe", "ok": True}).json()["stage"] == "wipe"
    r = client.post("/api/plan/advance", json={"serial": "NOWIPE-1", "stage": "wipe", "ok": True}).json()
    assert r["next"] == "poweroff" and r["state"] == "halted"
    assert "no successful wipe certificate for MZVLB256HAHQ NOWIPEDISK01" in r["reason"]
    page = client.get(f"/devices/{tag}").text
    assert "no successful wipe certificate" in page
    # next network boot shows the menu again (no stage served) and the disk was never touched by burn-in or Windows
    assert client.get("/api/boot/next", params={"serial": "NOWIPE-1"}).text.strip() == "#!ipxe\nexit"


def test_no_disk_means_no_wipe(client):
    """A machine whose drive is hidden (RAID On): inventory has no disk, nwipe's log names no drive. Neither may count."""
    import copy

    client.get("/api/boot/start", params={"serial": "NODISK-1", "plan": "standard"})
    inv = copy.deepcopy(SAMPLE_INVENTORY); inv["serial"] = "NODISK-1"; inv["asset_tag"] = None
    inv["components"] = [c for c in inv["components"] if c["kind"] != "disk"]
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    client.post("/api/plan/advance", json={"serial": "NODISK-1", "stage": "inventory", "ok": True})
    client.post("/api/plan/advance", json={"serial": "NODISK-1", "stage": "hwwipe", "ok": True})
    # nwipe found nothing: the log has a header, no "Found" line and no status row
    log = "[2026/12/21 19:17:01] notice: nwipe 0.38\n[2026/12/21 19:17:01] notice: Nwipe successfully completed\n"
    client.put("/api/ingest/wipe-file", content=log.encode(), headers={"X-Filename": "nwipe_log_empty.txt", "X-System-Serial": "NODISK-1"})
    assert client.get(f"/api/devices/{tag}").json()["wipes"] == []
    r = client.post("/api/plan/advance", json={"serial": "NODISK-1", "stage": "wipe", "ok": True}).json()
    assert r["state"] == "halted" and "found no disk" in r["reason"] and "AHCI" in r["reason"]


def test_audit_failure_stages_and_realistic_seal(client):
    """The audit script's failure reports show as failed steps without touching the status; a 'sealed' body with the
    real script's shape (null battery, arrays, log tail, build string) sets os_installed."""
    import copy

    inv = copy.deepcopy(SAMPLE_INVENTORY); inv.update(serial="AUDIT-1", asset_tag=None)
    inv["components"][0]["serial"] = "AUDITDISK0001"
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    r = client.post("/api/ingest/windows", json={"serial": "AUDIT-1", "stage": "audit_error", "edition": "Microsoft Windows 11 Pro",
                                                 "details": {"error": "boom", "line": 77, "round": 1, "log": "a\nb"}})
    assert r.status_code == 200 and r.json()["status"] == "inventoried"
    r = client.post("/api/ingest/windows", json={"serial": "AUDIT-1", "stage": "seal_failed", "details": {"exit_code": 1, "sysprep_errors": "x", "log": ""}})
    assert r.status_code == 200 and r.json()["status"] == "inventoried"
    tests = {t["kind"]: t["status"] for t in client.get(f"/api/devices/{tag}").json()["tests"]}
    assert tests["windows_audit_error"] == "fail" and tests["windows_seal_failed"] == "fail"
    sealed = {"asset_tag": tag, "stage": "sealed", "activation": "Licensed", "edition": "Microsoft Windows 11 Pro",
              "details": {"updates_installed": 3, "rounds": 2, "battery": None, "problem_devices": [], "scrubbed": ["C:\\Windows\\Panther\\unattend.xml"],
                          "edition": "Microsoft Windows 11 Pro", "build": "26100", "log": "2026-12-23T10:00:00 sealing"}}
    r = client.post("/api/ingest/windows", json=sealed)
    assert r.status_code == 200 and r.json()["status"] == "os_installed"


def test_wiped_survives_later_inventories(client):
    """Burn-in and functional stages upload an inventory too; that must not drop 'wiped' back to 'inventoried'."""
    import copy

    inv = copy.deepcopy(SAMPLE_INVENTORY); inv.update(serial="KEEPWIPE-1", asset_tag=None)
    inv["components"][0]["serial"] = "KEEPWIPEDISK1"
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    client.put("/api/ingest/wipe-file", content=SAMPLE_NWIPE_LOG.replace("S4ELNX0M123456", "KEEPWIPEDISK1").encode(),
               headers={"X-Filename": "nwipe_log_keep.txt", "X-System-Serial": "KEEPWIPE-1"})
    assert client.get(f"/api/devices/{tag}").json()["status"] == "wiped"
    client.post("/api/ingest/inventory", json=inv)   # burn-in stage re-inventories the same machine
    assert client.get(f"/api/devices/{tag}").json()["status"] == "wiped"
    inv2 = copy.deepcopy(inv); inv2["components"][0]["serial"] = "SWAPPEDDISK99"   # a different, unwiped disk appears
    client.post("/api/ingest/inventory", json=inv2)
    assert client.get(f"/api/devices/{tag}").json()["status"] == "inventoried"


def test_default_plan_is_unattended(client):
    """Menu / API without a plan name start the unattended plan: inventory → wipe → burn-in → Windows, no functional test."""
    r = client.get("/api/boot/start", params={"serial": "DEFPLAN-1"})
    assert r.status_code == 200 and "set plan_stage inventory" in r.text
    dev = client.get("/api/devices/by-serial/DEFPLAN-1").json()
    plan = client.get(f"/api/devices/{dev['asset_tag']}").json()["plan"]
    assert plan["name"] == "unattended"
    assert [s["title"] for s in plan["steps"]] == ["Inventory", "Fast erase (drive command)", "Wipe (ShredOS)", "Burn-in", "Windows install"]
    # the portal's plan selector offers it first, so it is the preselected choice
    page = client.get(f"/devices/{dev['asset_tag']}").text
    assert page.index('value="unattended"') < page.index('value="standard"')


def test_windows_install_boots_local_until_sealed(client):
    """Setup reboots 2-3 times; each PXE boot in between must go to the local disk, not back into WinPE or the menu."""
    import copy
    assert "set plan_stage inventory" in client.get("/api/boot/start", params={"serial": "WINLOOP1", "plan": "standard_windows"}).text
    inv = copy.deepcopy(SAMPLE_INVENTORY); inv.update(serial="WINLOOP1", asset_tag=None)
    inv["components"][0]["serial"] = "WINLOOPDISK01"
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    client.put("/api/ingest/wipe-file", content=SAMPLE_NWIPE_LOG.replace("S4ELNX0M123456", "WINLOOPDISK01").encode(),
               headers={"X-Filename": "nwipe_log_winloop.txt", "X-System-Serial": "WINLOOP1"})  # the wipe stage needs a certificate
    for stage in ("inventory", "hwwipe", "wipe", "burnin", "functional"):
        client.post("/api/plan/advance", json={"serial": "WINLOOP1", "stage": stage, "ok": True})
    assert "set plan_stage windows" in client.get("/api/boot/next", params={"serial": "WINLOOP1"}).text
    client.post("/api/ingest/windows", json={"serial": "WINLOOP1", "stage": "winpe_start", "details": {}})
    assert "set plan_stage windows" in client.get("/api/boot/next", params={"serial": "WINLOOP1"}).text  # WinPE may retry
    client.post("/api/ingest/windows", json={"serial": "WINLOOP1", "stage": "setup_started", "details": {"disk": "x"}})
    plan = client.get(f"/api/devices/{tag}").json()["plan"]
    assert plan["state"] == "done" and "windows" in plan["done"]
    for _ in range(3):  # Setup's reboots
        assert "set plan_stage local" in client.get("/api/boot/next", params={"serial": "WINLOOP1"}).text
    client.post("/api/ingest/windows", json={"serial": "WINLOOP1", "stage": "sealed", "edition": "Pro", "activation": "Licensed", "details": {}})
    assert client.get("/api/boot/next", params={"serial": "WINLOOP1"}).text.strip() == "#!ipxe\nexit"
    assert client.get(f"/api/devices/{tag}").json()["status"] == "os_installed"

    # a manual install from the menu (no pipeline) gets the same protection, and a failure gives the menu back
    inv2 = copy.deepcopy(SAMPLE_INVENTORY); inv2.update(serial="WINLOOP2", asset_tag=None)
    client.post("/api/ingest/inventory", json=inv2)
    client.post("/api/ingest/windows", json={"serial": "WINLOOP2", "stage": "setup_started", "details": {}})
    assert "set plan_stage local" in client.get("/api/boot/next", params={"serial": "WINLOOP2"}).text
    client.post("/api/ingest/windows", json={"serial": "WINLOOP2", "stage": "failed", "details": {"error": "setup.exe exit 1"}})
    assert client.get("/api/boot/next", params={"serial": "WINLOOP2"}).text.strip() == "#!ipxe\nexit"


def test_hardware_wipe_certifies_and_skips_shredos(client):
    """The agent erased the drive with NVMe Sanitize: a certificate is stored, the device is wiped, and the ShredOS
    overwrite stage is marked done without running."""
    import copy
    from pathlib import Path

    client.get("/api/boot/start", params={"serial": "HW-1", "plan": "standard"})
    inv = copy.deepcopy(SAMPLE_INVENTORY); inv.update(serial="HW-1", asset_tag=None)
    inv["components"][0]["serial"] = "HWDISK0001"
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    assert client.post("/api/plan/advance", json={"serial": "HW-1", "stage": "inventory", "ok": True}).json()["stage"] == "hwwipe"
    r = client.post("/api/ingest/wipe", json={
        "serial": "HW-1", "drive_serial": "HWDISK0001", "drive_model": "MZVLB256HAHQ", "drive_size": 256060514304,
        "device_node": "/dev/nvme0n1", "method": "NVMe Sanitize (block erase)", "verify": "sampled 66/66 blocks zero",
        "status": "success", "started_at": "2026-12-23T10:00:00", "finished_at": "2026-12-23T10:03:12",
        "log": "sanitize started\nSanitize Status: 0x101 completed"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "success" and body["device_status"] == "wiped" and body["component_id"]
    dev = client.get(f"/api/devices/{tag}").json()
    w = dev["wipes"][0]
    assert w["method"] == "NVMe Sanitize (block erase)" and w["source"] == "agent" and w["drive_serial"] == "HWDISK0001"
    cert = client.get(f"/certificates/{w['id']}")
    assert cert.status_code == 200 and b"Result: ERASED" in cert.content and b"HWDISK0001" in cert.content
    # the stage reports done: the overwrite is skipped and burn-in is next
    r = client.post("/api/plan/advance", json={"serial": "HW-1", "stage": "hwwipe", "ok": True, "note": "nvme0n1 erased in 3 min"}).json()
    assert r == {"next": "reboot", "stage": "burnin", "state": "active"}
    plan = client.get(f"/api/devices/{tag}").json()["plan"]
    assert "wipe" in plan["done"] and "skipped" in plan["note"]
    assert "set plan_stage burnin" in client.get("/api/boot/next", params={"serial": "HW-1"}).text
    # a failed hardware erase does not certify anything
    r = client.post("/api/ingest/wipe", json={"serial": "HW-1", "drive_serial": "HWDISK0001", "method": "ATA Secure Erase",
                                              "status": "failed", "reason": "drive frozen"}).json()
    assert r["status"] == "failed"
    # the PDF report names the NIST level next to the method
    import io
    from pypdf import PdfReader
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(client.get(f"/devices/{tag}/report.pdf?lang=en").content)).pages)
    assert "NIST Purge" in text and "Emissions avoided" in text


def test_public_report_page(client):
    """The QR label opens /r/<token>: the customer datasheet (facts, test result, no erasure records, no portal links)."""
    import copy
    inv = copy.deepcopy(SAMPLE_INVENTORY); inv.update(serial="PUB-1", asset_tag=None)
    inv["components"][0]["serial"] = "PUBDISK0001"
    tag = client.post("/api/ingest/inventory", json=inv).json()["asset_tag"]
    dev = client.get(f"/api/devices/{tag}").json()
    url = dev["report_url"]
    assert "/r/" in url and len(url.rsplit("/", 1)[1]) >= 8
    token = url.rsplit("/", 1)[1]
    # only the inventory so far: battery and drive health come from it, memory and processor are listed as not tested
    page = client.get(f"/r/{token}?lang=en").text
    assert "Datasheet" in page and "EliteBook 840 G6" in page
    assert "/devices/" not in page   # no way into the portal from the public page
    # wipe + tests + Windows
    client.post("/api/ingest/wipe", json={"serial": "PUB-1", "drive_serial": "PUBDISK0001", "drive_model": "MZVLB256HAHQ",
                                          "method": "ATA Secure Erase (enhanced)", "verify": "sampled 66/66 blocks zero", "status": "success"})
    client.post("/api/ingest/test", json={"serial": "PUB-1", "kind": "burnin", "status": "pass", "summary": "30 min",
                                          "results": {"minutes": 30, "peak_temp_c": 78, "throttle_pct": 3, "problems": [],
                                                      "disk": {"nvme0n1": {"read_MBps": 1800, "write_MBps": 0, "errors": 0}}}})
    client.post("/api/ingest/test", json={"serial": "PUB-1", "kind": "functional", "status": "pass",
                                          "results": {"screen": {"result": "pass"}, "keyboard": {"result": "pass", "note": "all keys"}}})
    client.post("/api/ingest/windows", json={"serial": "PUB-1", "stage": "sealed", "edition": "Pro", "activation": "Licensed", "details": {}})
    page = client.get(f"/r/{token}?lang=en").text
    assert "Passed with 1 remark" in page and "82% of new capacity" in page   # battery 82 % is under the 85 % pass threshold
    assert "Windows 11 Pro" in page and "activated" in page and "Memory, Processor" in page
    # erasure records, prices and the lot stay out of the customer's page
    assert "PUBDISK0001" not in page and "Secure Erase" not in page and "wipe" not in page.lower()
    sv = client.get(f"/r/{token}").text
    assert "Datablad" in sv and "Godkänd med 1 anmärkning" in sv and "Raderad" not in sv
    # the datasheet PDF, from both sides; the condition report with the certificates is portal-only
    pdf = client.get(f"/r/{token}/datasheet.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert client.get(f"/devices/{tag}/datasheet.pdf?lang=en").status_code == 200
    assert client.get(f"/r/{token}/report.pdf").status_code == 404
    # certificate download is limited to this device's successful wipes
    wid = client.get(f"/api/devices/{tag}").json()["wipes"][0]["id"]
    assert client.get(f"/r/{token}/certificate/{wid}").status_code == 200
    other = client.get("/api/devices").json()
    foreign = next(d for d in other if d["asset_tag"] != tag)
    assert client.get(f"/r/{foreign['report_url'].rsplit('/', 1)[1]}/certificate/{wid}").status_code == 404
    assert client.get("/r/doesnotexist1").status_code == 404
    # the technician's scanner resolves the same URL to the device page; the label carries it
    r = client.get("/go", params={"tag": url}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/devices/{tag}"
    assert token in client.get(f"/devices/{tag}/label").text
    assert url in client.get(f"/devices/{tag}").text


def test_impact_estimate():
    from app.services import impact
    e = impact.estimate("laptop")
    assert e["saved_kg"] == 310 and e["new_kg"] == 331 and e["tree_years"] == 15 and e["car_km"] == 1820


def test_certificate_from_an_earlier_run_does_not_skip_the_wipe(client):
    """A machine that was wiped, sold and came back holds a new owner's data: only certificates from this run count."""
    import copy
    from datetime import timedelta

    from app.db import SessionLocal
    from app.models import WipeRecord

    inv = copy.deepcopy(SAMPLE_INVENTORY); inv.update(serial="BACK-1", asset_tag=None)
    inv["components"][0]["serial"] = "BACKDISK0001"
    client.post("/api/ingest/inventory", json=inv)
    wid = client.post("/api/ingest/wipe", json={"serial": "BACK-1", "drive_serial": "BACKDISK0001", "status": "success",
                                                "method": "NVMe Sanitize (block erase)"}).json()["id"]
    with SessionLocal() as db:
        w = db.get(WipeRecord, wid)
        w.created_at -= timedelta(days=200)
        db.commit()
    client.get("/api/boot/start", params={"serial": "BACK-1", "plan": "wipe_test"})
    client.post("/api/ingest/inventory", json=inv)
    client.post("/api/plan/advance", json={"serial": "BACK-1", "stage": "inventory", "ok": True})
    # the fast erase could not handle the drive: ShredOS must run, and cannot pass on the old certificate either
    r = client.post("/api/plan/advance", json={"serial": "BACK-1", "stage": "hwwipe", "ok": True}).json()
    assert r["stage"] == "wipe"
    r = client.post("/api/plan/advance", json={"serial": "BACK-1", "stage": "wipe", "ok": True}).json()
    assert r["state"] == "halted" and "BACKDISK0001" in r["reason"]


def test_audit_script_copies_match_and_resume_command_is_double_quoted():
    """powershell.exe -File takes single quotes literally, so a resume command that uses them never starts the script."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    src = (root / "windows/audit/audit.ps1").read_bytes()
    assert src == (root / "netboot/http/windows/audit.ps1").read_bytes()
    cmd = next(l for l in src.decode().splitlines() if l.strip().startswith("$cmd ="))
    assert "'" not in cmd and "-Round" in cmd and len(cmd) < 200
