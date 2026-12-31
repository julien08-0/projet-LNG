# core/constraints.py
# Physical constraint checks shared by the voyage planner and the alerts.
# Timing constraints (laycan, delivery window, terminal outages) live in
# core/voyage.py, where the timeline they apply to is built.

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import MAX_DRAFT_M


def check_draft_compatibility(vessel_class, terminal_max_draft_m):
    """Can a laden vessel of this class berth at a terminal with this max draft?"""
    vessel_draft = MAX_DRAFT_M[vessel_class]
    return {
        "compatible":           vessel_draft <= terminal_max_draft_m,
        "vessel_class":         vessel_class,
        "vessel_draft_m":       vessel_draft,
        "terminal_max_draft_m": terminal_max_draft_m,
        "shortfall_m":          round(max(0.0, vessel_draft - terminal_max_draft_m), 2),
    }


def berth_conflicts(slots, berths_by_terminal):
    """
    slots: [{"terminal_id", "start", "end", "label"}] (datetimes).
    Returns every moment a terminal would need more berths than it has:
    [{"terminal_id", "at", "labels"}].
    """
    conflicts = []
    by_terminal = {}
    for s in slots:
        by_terminal.setdefault(s["terminal_id"], []).append(s)
    for tid, items in by_terminal.items():
        for s in items:
            concurrent = [o for o in items if o["start"] <= s["start"] < o["end"]]
            if len(concurrent) > berths_by_terminal[tid]:
                conflicts.append({"terminal_id": tid, "at": s["start"], "labels": sorted(o["label"] for o in concurrent)})
    return conflicts


if __name__ == "__main__":
    from datetime import datetime, timedelta

    print("=== core/constraints.py ===")
    assert check_draft_compatibility("Q-Max", 12.0)["compatible"] is False
    assert check_draft_compatibility("Q-Flex", 12.0)["compatible"] is True
    print("  draft: Q-Max (12.5 m) can't berth at a 12.0 m terminal, Q-Flex can")

    t0 = datetime(2025, 3, 1)
    slots = [{"terminal_id": "X", "start": t0, "end": t0 + timedelta(hours=24), "label": "A"},
             {"terminal_id": "X", "start": t0 + timedelta(hours=6), "end": t0 + timedelta(hours=30), "label": "B"}]
    assert berth_conflicts(slots, {"X": 2}) == []
    assert berth_conflicts(slots, {"X": 1})[0]["labels"] == ["A", "B"]
    print("  berths: two overlapping loadings fit 2 berths, not 1")
    print("\nOK")
