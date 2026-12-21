"""Book in the computers of a Medusa buyback purchase order ("Begagnat inköp") as one lot.

One device per purchased unit, named after the purchase order reference, with the model text and the unit price
(SEK excl. VAT) from the order line. Serial numbers the seller sent are set right away, so the bench inventory
boot finds the device by serial; units without one get a device (and a QR label) to be matched at book-in.
Running the import again only adds what is missing, so it can be repeated when the order changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Device
from . import devices as devsvc


@dataclass
class ImportResult:
    lot: str
    created: list[str] = field(default_factory=list)      # new asset tags
    attached: list[str] = field(default_factory=list)     # devices already here (same serial) now in the lot
    serials_set: list[str] = field(default_factory=list)  # placeholder devices that got a serial
    conflicts: list[str] = field(default_factory=list)    # serials already on another purchase line

    @property
    def summary(self) -> str:
        parts = [f"{len(self.created)} created"]
        if self.attached:
            parts.append(f"{len(self.attached)} already booked in, added to the lot")
        if self.serials_set:
            parts.append(f"{len(self.serials_set)} serial numbers filled in")
        if self.conflicts:
            parts.append(f"skipped serials on another purchase: {', '.join(self.conflicts)}")
        return f"Lot {self.lot}: " + ", ".join(parts)


def import_purchase_order(db: Session, po: dict, actor: str = "medusa") -> ImportResult:
    if po.get("kind") != "BUYBACK":
        raise ValueError("Only buyback purchase orders (Begagnat inköp) can be imported")
    if po.get("status") == "CANCELLED":
        raise ValueError("The purchase order is cancelled")
    lot = (po.get("reference") or f"PO-{po.get('display_id')}")[:64]
    seller = (po.get("supplier") or {}).get("name")
    note = f"Bought from {seller} on {lot}" if seller else f"Bought on {lot}"
    result = ImportResult(lot=lot)

    for line in po.get("items") or []:
        line_id = line["id"]
        title = (line.get("title") or "").strip()[:128] or None
        price = float(line.get("unit_cost") or 0)
        quantity = int(line.get("quantity") or 0)
        mine = list(db.scalars(select(Device).where(Device.medusa_po_item_id == line_id).order_by(Device.id)))
        known = {(d.serial or "").lower() for d in mine if d.serial}

        for raw in line.get("serial_numbers") or []:
            serial = devsvc.clean_serial(raw)
            if not serial or serial.lower() in known:
                continue
            existing = devsvc.get_by_serial(db, serial)
            if existing is not None:
                if existing.medusa_po_item_id and existing.medusa_po_item_id != line_id:
                    result.conflicts.append(serial)
                    continue
                # Booked in at the bench before the import: adopt it into the lot.
                existing.medusa_po_item_id = line_id
                existing.lot = existing.lot or lot
                if existing.purchase_price is None:
                    existing.purchase_price = price
                mine.append(existing)
                result.attached.append(existing.asset_tag)
            else:
                blank = next((d for d in mine if not d.serial), None)
                if blank is not None:
                    blank.serial = serial
                    result.serials_set.append(blank.asset_tag)
                else:
                    dev = devsvc.create(db, serial=serial, model=title, lot=lot, purchase_price=price, notes=note,
                                        medusa_po_item_id=line_id, actor=actor)
                    mine.append(dev)
                    result.created.append(dev.asset_tag)
            known.add(serial.lower())

        while len(mine) < quantity:
            dev = devsvc.create(db, model=title, lot=lot, purchase_price=price, notes=note,
                                medusa_po_item_id=line_id, actor=actor)
            mine.append(dev)
            result.created.append(dev.asset_tag)
    db.flush()
    return result
