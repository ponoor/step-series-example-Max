"""Give number boxes the range of the argument they feed (spec/osc-commands.yaml).

    python dev/fix_ranges.py --board STEP400 STEP400.maxpat [--dry-run] [--table OUT.yaml]

Uses the value tracing of lint.py. Only ``number`` and ``flonum`` boxes whose value
reaches one argument of a command are changed (``minimum`` and ``maximum``). Not
touched: motor ID boxes (1-4 and 255 cannot be written as one range), arguments the
YAML gives no range for, boxes that feed arguments with different ranges.
"""
import argparse
import math
from pathlib import Path

import yaml

import lint
import maxpat
from spec import DEFAULT_YAML, Spec, allowed


def plan(patch, spec, board):
    sends, _ = lint.collect_sends(patch)
    rows, untraced = lint.check_values(patch, sends, spec, board)
    per_box = {}
    skipped = []
    for row in rows:
        if row["maxclass"] not in ("number", "flonum") or row["verdict"] in ("ok", "extra"):
            continue
        command = spec.commands[row["address"]]
        arg = next(a for a in spec.args(command, board) if a["name"] == row["arg"])
        low, high, extra = allowed(arg, board)
        if extra:
            skipped.append((row, "motor ID (1-4 and 255)"))
            continue
        if low is None:
            skipped.append((row, "the YAML gives no range"))
            continue
        per_box.setdefault((row["path"], row["id"]), []).append((row, arg, low, high))
    changes = []
    for (path, id_), items in per_box.items():
        ranges = {(low, high) for _, _, low, high in items}
        if len(ranges) > 1:
            skipped.append((items[0][0], "feeds arguments with different ranges {}".format(sorted(ranges))))
            continue
        low, high = ranges.pop()
        box = patch.patchers[path].boxes[id_]
        row, arg = items[0][0], items[0][1]
        if box.maxclass == "number":
            new_low, new_high = math.ceil(low), math.floor(high)
        else:
            new_low, new_high = float(low), float(high)
        changes.append({"path": path, "id": id_, "maxclass": box.maxclass,
                        "feeds": ["{} {}".format(r["address"], r["arg"]) for r, _, _, _ in items],
                        "verdict": row["verdict"],
                        "old": [box.raw.get("minimum"), box.raw.get("maximum")],
                        "new": [new_low, new_high]})
    return changes, skipped, untraced


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--board", required=True, choices=["STEP400", "STEP800"])
    parser.add_argument("patch")
    parser.add_argument("--yaml", default=str(DEFAULT_YAML))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--table")
    options = parser.parse_args()
    patch = maxpat.load(options.patch)
    changes, skipped, _ = plan(patch, Spec(options.yaml), options.board)
    for c in changes:
        box = patch.patchers[c["path"]].boxes[c["id"]]
        box.set("minimum", c["new"][0])
        box.set("maximum", c["new"][1])
    if options.table:
        Path(options.table).write_text(
            yaml.safe_dump(changes, allow_unicode=True, sort_keys=False, width=100000),
            encoding="utf-8")
    if not options.dry_run:
        maxpat.write(options.patch, patch)
    print("{} boxes {}; {} not touched".format(
        len(changes), "would change" if options.dry_run else "changed", len(skipped)))
    for row, why in skipped:
        print("  not touched: {} {} {} ({})".format(row["path"], row["id"], row["address"], why))


if __name__ == "__main__":
    main()
