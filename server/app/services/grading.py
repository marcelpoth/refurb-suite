"""Suggest a cosmetic/technical grade from what the machines reported. The operator confirms or overrides."""
from __future__ import annotations

from ..config import settings


def refresh_suggestion(dev) -> None:
    score = 0  # 0 = A, each problem pushes it down
    reasons: list[str] = []

    if dev.battery_health is not None:
        if dev.battery_health < settings.battery_grade_c:
            score = max(score, 3); reasons.append("battery below C threshold")
        elif dev.battery_health < settings.battery_grade_b:
            score = max(score, 2); reasons.append("battery below B threshold")
        elif dev.battery_health < settings.battery_grade_a:
            score = max(score, 1); reasons.append("battery below A threshold")

    for comp in dev.components:
        if comp.kind != "disk":
            continue
        h = comp.health
        if h.get("reallocated", 0) or h.get("pending", 0) or h.get("uncorrectable", 0):
            score = max(score, 3); reasons.append(f"disk {comp.model} has bad sectors")
        if (h.get("percent_used") or 0) >= settings.ssd_wear_fail_percent:
            score = max(score, 3); reasons.append(f"disk {comp.model} worn out")
        if h.get("smart_passed") is False:
            score = max(score, 3); reasons.append(f"disk {comp.model} failed SMART")

    for t in dev.tests:
        if t.status == "fail":
            score = max(score, 2); reasons.append(f"{t.kind} test failed")
        if t.kind == "functional":
            failed = [k for k, v in t.results.items() if isinstance(v, dict) and v.get("result") == "fail"]
            if failed:
                score = max(score, 2 if len(failed) == 1 else 3)
                reasons.append("functional: " + ", ".join(failed))

    dev.grade_suggested = "ABCD"[min(score, 3)]
    return reasons
