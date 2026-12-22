"""Summarize actual repair attempts against the last retained proof."""

import argparse
import json
from pathlib import Path


def evaluate(log):
    remaining = set(log["defects"])
    if len(remaining) != len(log["defects"]):
        raise ValueError("Give each initial defect a unique label")
    seen = set()
    repeats = {}
    stalled = 0
    retained = None
    revert = False
    for attempt in log["attempts"]:
        key = attempt["attempt"]
        technique = attempt["technique"]
        if not key or key in seen or not technique or not attempt["evidence"]:
            raise ValueError(
                "Record a unique actual attempt, technique and comparison evidence"
            )
        reopened = attempt.get("reopened", [])
        if not isinstance(reopened, list) or any(
            not isinstance(label, str) or not label.strip() for label in reopened
        ):
            raise ValueError("Reopened findings need nonempty labels")
        if len(set(reopened)) != len(reopened) or remaining.intersection(reopened):
            raise ValueError("Reopen only findings outside the current unresolved set")
        remaining.update(reopened)
        for label in reopened:
            repeats.pop(label, None)
        if not remaining:
            raise ValueError("Record the newly observed defect before another attempt")
        seen.add(key)
        comparison = attempt["comparison"]
        targets = set(attempt["targets"])
        if not targets or not targets <= remaining or set(comparison) != remaining:
            raise ValueError(
                "Identify targeted defects and compare every defect on the retained proof"
            )
        if set(comparison.values()) - {"resolved", "improved", "unchanged", "worse"}:
            raise ValueError(
                "Use resolved, improved, unchanged or worse for each defect"
            )
        revert = bool(attempt["new_defects"] or "worse" in comparison.values())
        improved = not revert and bool(
            {"resolved", "improved"} & set(comparison.values())
        )
        stalled = 0 if improved else stalled + 1
        for defect in targets:
            previous, count = repeats.get(defect, (None, 0))
            repeats[defect] = (technique, count + 1 if previous == technique else 1)
        if improved:
            remaining -= {
                key for key, status in comparison.items() if status == "resolved"
            }
            retained = attempt["attempt"]
    change = sorted(
        defect for defect in remaining if repeats.get(defect, (None, 0))[1] >= 2
    )
    if not remaining:
        action = "resolved"
    elif len(seen) >= 8:
        action = "escalate"
    elif stalled >= 3:
        action = "investigate"
    elif change:
        action = "change_technique"
    else:
        action = "continue"
    return {
        "attempts": len(seen),
        "stalled": stalled,
        "remaining": sorted(remaining),
        "retained": retained,
        "revert": revert,
        "change_technique": change,
        "next": action,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(json.loads(args.ledger.read_text())), indent=2))
