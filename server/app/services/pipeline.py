"""Bench pipeline: a per-device sequence of boot stages that runs without anyone touching the menu.

The iPXE menu asks  GET /api/boot/next?serial=...  on every boot. While a device has an active plan the
answer is a tiny iPXE script that sets ${plan_stage} (a label in boot.ipxe) and the menu jumps there
instead of showing itself. Each stage reports back through  POST /api/plan/advance  and reboots when the
server says there is more to do, or powers off when the plan is finished or halted.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import Device, utcnow

# First entry = default (portal select, menu, /api/boot/start without ?plan=).
# "hwwipe" is the drive's own erase command (NVMe Sanitize/Format, ATA Secure Erase) run by the Alpine agent: minutes
# instead of hours and NIST SP 800-88 "Purge". When it certifies every disk, the ShredOS overwrite ("wipe") that follows
# is skipped; a drive it could not erase (frozen, unsupported) is left for ShredOS.
PLANS: dict[str, list[str]] = {
    "unattended": ["inventory", "hwwipe", "wipe", "burnin", "windows"],
    "standard": ["inventory", "hwwipe", "wipe", "burnin", "functional"],
    "standard_windows": ["inventory", "hwwipe", "wipe", "burnin", "functional", "windows"],
    "test_only": ["inventory", "burnin", "functional"],
    "wipe_test": ["inventory", "hwwipe", "wipe", "burnin"],
}
PLAN_TITLES = {
    "unattended": "Inventory → erase → burn-in → Windows 11 (nobody needed at the machine)",
    "standard": "Inventory → erase → burn-in → functional test",
    "standard_windows": "Inventory → erase → burn-in → functional test → Windows 11",
    "test_only": "Inventory → burn-in → functional test (no wipe)",
    "wipe_test": "Inventory → erase → burn-in (no human needed)",
}
DEFAULT_PLAN = next(iter(PLANS))
STAGE_TITLES = {"inventory": "Inventory", "hwwipe": "Fast erase (drive command)", "wipe": "Wipe (ShredOS)", "burnin": "Burn-in",
                "functional": "Functional test", "windows": "Windows install"}
WIPE_STAGES = ("hwwipe", "wipe")
# Which boot.ipxe label runs a stage, and the kernel options the Alpine agent needs to know it is in a plan.
STAGE_LABELS = {"inventory": "inventory", "hwwipe": "hwwipe", "wipe": "shredos_plan", "burnin": "burnin",
                "functional": "functional", "windows": "windows"}


def get(dev: Device) -> dict | None:
    return json.loads(dev.plan_json) if dev.plan_json else None


def _save(dev: Device, plan: dict | None) -> None:
    dev.plan_json = json.dumps(plan) if plan else None


def start(db: Session, dev: Device, name: str) -> dict:
    if name not in PLANS:
        raise ValueError(f"unknown plan '{name}'; choose one of {', '.join(PLANS)}")
    plan = {"name": name, "stages": list(PLANS[name]), "done": [], "state": "active", "halt_reason": None, "note": None,
            "started_at": utcnow().isoformat(timespec="seconds"), "updated_at": utcnow().isoformat(timespec="seconds")}
    _save(dev, plan)
    db.flush()
    return plan


def cancel(db: Session, dev: Device) -> None:
    _save(dev, None)
    db.flush()


def current_stage(dev: Device) -> str | None:
    plan = get(dev)
    if not plan or plan["state"] != "active":
        return None
    for s in plan["stages"]:
        if s not in plan["done"]:
            return s
    return None


def advance(db: Session, dev: Device, stage: str, ok: bool, reason: str | None = None, note: str | None = None) -> dict:
    """A stage finished. Returns {"next": "reboot"|"poweroff", "stage": <next stage or None>, "state": ...}.
    `note` is free text from the stage (the agent reports how it armed the next network boot); the last one is kept."""
    plan = get(dev)
    if not plan or plan["state"] != "active":
        return {"next": "poweroff", "stage": None, "state": plan["state"] if plan else "none"}
    cur = current_stage(dev)
    if stage != cur:
        # A stage we did not ask for (someone ran it by hand): record nothing, keep the plan where it is.
        return {"next": "poweroff", "stage": cur, "state": "active", "note": f"expected stage {cur}, got {stage}"}
    plan["updated_at"] = utcnow().isoformat(timespec="seconds")
    if note:
        plan["note"] = f"{STAGE_TITLES.get(stage, stage)}: {note}"
    if ok and stage == "wipe":
        # The hook only knows that it uploaded files. Whether every disk the inventory saw really has a successful
        # certificate is decided here, so a ShredOS that found no drive (RAID/VMD mode, missing driver) cannot
        # move the plan on to burn-in or a Windows install on an unwiped disk.
        missing = unwiped_disks(db, dev, since=datetime.fromisoformat(plan["started_at"]))
        if not dev.disks:
            ok = False
            reason = ("the inventory found no disk in this machine, so nothing could be wiped or certified. On Dell/HP/"
                      "Lenovo this usually means SATA operation 'RAID On': the NVMe drive is hidden from Linux. Set it to "
                      "AHCI in BIOS setup and start the pipeline again")
        elif missing:
            ok = False
            reason = ("no successful wipe certificate for " + ", ".join(missing)
                      + " (ShredOS did not see or did not finish this drive; check the uploaded nwipe log under Wipes, "
                        "and set SATA/VMD to AHCI in the firmware if nwipe found no drives)")
    if not ok:
        plan["state"] = "halted"
        plan["halt_reason"] = f"{STAGE_TITLES.get(stage, stage)} failed" + (f": {reason}" if reason else "")
        _save(dev, plan)
        db.flush()
        return {"next": "poweroff", "stage": None, "state": "halted", "reason": plan["halt_reason"]}
    plan["done"].append(stage)
    if stage == "hwwipe" and current_stage_of(plan) == "wipe" and dev.disks \
            and not unwiped_disks(db, dev, since=datetime.fromisoformat(plan["started_at"])):
        # Every disk got a successful certificate from the drive's own erase command in this run: the overwrite
        # with ShredOS would only cost hours, so it is marked done. Drives the command could not erase keep it.
        plan["done"].append("wipe")
        skip = "ShredOS overwrite skipped: every disk already erased and certified"
        plan["note"] = f"{plan['note']} · {skip}" if plan.get("note") else f"{STAGE_TITLES[stage]}: {skip}"
    if len(plan["done"]) >= len(plan["stages"]):
        plan["state"] = "done"
        _save(dev, plan)
        db.flush()
        return {"next": "poweroff", "stage": None, "state": "done"}
    _save(dev, plan)
    db.flush()
    nxt = current_stage(dev)
    return {"next": "reboot", "stage": nxt, "state": "active"}


def current_stage_of(plan: dict) -> str | None:
    for s in plan["stages"]:
        if s not in plan["done"]:
            return s
    return None


def unwiped_disks(db: Session, dev: Device, since: datetime) -> list[str]:
    """Disks of the device without a successful wipe since `since` (the start of the plan), as 'model serial' strings.
    Older certificates do not count: a machine that was sold and came back holds a new owner's data. Links loose
    certificates first."""
    from . import devices as devsvc  # local import: devices is the lower layer, but keep this module importable alone
    devsvc.relink_wipes(db, dev, actor="pipeline")
    db.flush()
    db.expire(dev, ["components", "wipes"])
    return [" ".join(x for x in (d.model, d.serial) if x) or f"disk #{d.id}"
            for d in dev.disks if not any(w.status == "success" and w.created_at >= since for w in d.wipes)]


def halt(db: Session, dev: Device, reason: str) -> None:
    plan = get(dev)
    if plan and plan["state"] == "active":
        plan["state"] = "halted"
        plan["halt_reason"] = reason
        plan["updated_at"] = utcnow().isoformat(timespec="seconds")
        _save(dev, plan)
        db.flush()


WINDOWS_INSTALL_WINDOW = timedelta(hours=6)


def windows_in_progress(dev: Device) -> datetime | None:
    """When WinPE has launched Windows Setup and neither 'sealed' nor 'failed' has come back yet, return the start time.

    Windows Setup reboots the machine two or three times before the audit script seals it. With the network first in
    the boot order every one of those reboots comes back here, so the answer must be 'boot the local disk', not the menu
    and never the Windows stage again. Six hours after the start the menu returns, so a dead install can be rescued.
    """
    for t in sorted(dev.tests, key=lambda t: (t.created_at, t.id), reverse=True):
        if t.kind in ("windows_sealed", "windows_failed"):
            return None
        if t.kind == "windows_setup_started":
            return t.created_at if utcnow() - t.created_at < WINDOWS_INSTALL_WINDOW else None
    return None


def boot_script(dev: Device | None) -> str:
    """The iPXE snippet the menu chains on every boot."""
    if dev is not None:
        started = windows_in_progress(dev)
        if started:
            return (f"#!ipxe\necho Windows install in progress on {dev.asset_tag} (Setup started {started:%H:%M} UTC): "
                    f"booting from local disk\nset plan_stage local\nset plan_opts\n")
    stage = current_stage(dev) if dev else None
    if not stage:
        return "#!ipxe\nexit\n"
    opts = "refurb_plan=1" if stage in ("inventory", "hwwipe", "burnin", "functional") else ""
    plan = get(dev)
    if stage == "inventory" and any(s in WIPE_STAGES for s in plan["stages"][plan["stages"].index("inventory") + 1:]):
        # A wipe follows: the agent may already make the disks unbootable (partition tables zeroed) once the
        # inventory is uploaded, so no reboot on the way to ShredOS can land in the previous owner's Windows.
        opts += " refurb_prewipe=1"
    return (f"#!ipxe\necho Pipeline {get(dev)['name']} for {dev.asset_tag}: next stage is {STAGE_TITLES[stage]}\n"
            f"set plan_stage {STAGE_LABELS[stage]}\nset plan_opts {opts}\n")


def summary(dev: Device) -> dict | None:
    plan = get(dev)
    if not plan:
        return None
    cur = current_stage(dev)
    return {**plan, "title": PLAN_TITLES.get(plan["name"], plan["name"]), "current": cur,
            "steps": [{"id": s, "title": STAGE_TITLES.get(s, s),
                       "state": "done" if s in plan["done"] else "current" if s == cur else "pending"} for s in plan["stages"]]}
