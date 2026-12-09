"""Generate STEP800.maxpat from the STEP400 master (first version, E1-c 2.5).

    python dev/gen_step800.py [--master STEP400.maxpat] [--out dev/out/STEP800.maxpat]
                              [--yaml PATH] [--table dev/board_text.yaml]
                              [--parts dev/parts/STEP800_parts.maxpat]

Reads the master, applies (in this order) and writes the result with maxpat.write:

1. ``only400__*`` boxes are deleted, with the lines that touch them (a subpatcher goes
   with everything in it).
2. Common rule: ``STEP400`` -> ``STEP800`` in the text of every box (so in subpatcher
   names, ``toSTEP400`` and ``fromSTEP400`` too) and in the items of every umenu.
3. board_text.yaml: ``text__*`` and ``swap__*`` single boxes get the STEP800 ``text`` or
   ``items`` of the table (the key is the varname).
4. ``motorid__*`` number boxes: ``maximum`` = number of motors of STEP800. A umenu with
   the motor IDs ``1..4`` and ``255`` becomes ``1..8`` and ``255``.
5. ``arg__<address>__<n>`` number boxes: ``minimum`` / ``maximum`` from the range of the
   argument on STEP800, when it differs from STEP400.
6. ``swap__config`` / ``swap__status``: the subpatcher (``patcher``) and the name of the
   box are taken from the parts patch. The box, its place and its lines stay; a different
   number of inlets / outlets stops the script.
   ``swap__servo_positions__*`` is NOT replaced yet (first version): it keeps the four
   STEP400 positions.
``appversion`` is the master's. The master is never written.
"""
import argparse
import math
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).parent))
import maxpat  # noqa: E402
from spec import DEFAULT_YAML, REPO, Spec, allowed  # noqa: E402

BOARD, TARGET = "STEP400", "STEP800"
ARG_RE = re.compile(r"^arg__(.+?)__(\d+)(?:__[b-z])?$")
SUBPATCHER_SWAPS = ("swap__config", "swap__status")


class Report:
    def __init__(self):
        self.lines = []
        self.counts = {}

    def add(self, key, what=None):
        self.counts[key] = self.counts.get(key, 0) + 1
        if what:
            self.lines.append("{}: {}".format(key, what))


def where(box):
    return "{} [{}]".format(box.path, box.id)


def varname(box):
    return box.raw.get("varname", "")


def set_attr(box, key, value):
    if key in box.raw:
        box.raw[key] = value
    else:
        box.set(key, value)


# --- 1. only400__ ------------------------------------------------------------

def delete_only400(patch, report):
    for patcher in list(patch.patchers.values()):
        raw = patcher.raw
        gone = {b.id for b in patcher.boxes.values() if varname(b).startswith("only400__")}
        if not gone:
            continue
        for bid in sorted(gone):
            report.add("deleted", where(patcher.boxes[bid]) + " " + patcher.boxes[bid].describe().split(" [", 1)[1][:-1])
        raw["boxes"] = [b for b in raw["boxes"] if b["box"]["id"] not in gone]
        before = len(raw["lines"])
        raw["lines"] = [l for l in raw["lines"]
                        if l["patchline"]["source"][0] not in gone
                        and l["patchline"]["destination"][0] not in gone]
        report.counts["deleted_lines"] = report.counts.get("deleted_lines", 0) + before - len(raw["lines"])


# --- 2. common rule ----------------------------------------------------------

def common_rule(patch, report):
    for box in patch.boxes():
        if BOARD in box.raw.get("text", ""):
            box.raw["text"] = box.raw["text"].replace(BOARD, TARGET)
            report.add("renamed_text")
        items = box.raw.get("items")
        if isinstance(items, list) and any(isinstance(i, str) and BOARD in i for i in items):
            box.raw["items"] = [i.replace(BOARD, TARGET) if isinstance(i, str) else i for i in items]
            report.add("renamed_items")


# --- 3. board_text.yaml ------------------------------------------------------

def items_from_labels(labels):
    atoms = []
    for n, label in enumerate(labels):
        if n:
            atoms.append(",")
        for word in str(label).split():
            atoms.append(int(word) if re.fullmatch(r"-?\d+", word) else word)
    return atoms


def apply_table(patch, table, report):
    seen = set()
    for box in patch.boxes():
        entry = table.get(varname(box))
        if entry is None:
            continue
        seen.add(varname(box))
        if "text" in entry:
            set_attr(box, "text", entry["text"])
        if "items" in entry:
            set_attr(box, "items", items_from_labels(entry["items"]))
        report.add("board_text", "{} {}".format(varname(box), where(box)))
    missing = sorted(set(table) - seen)
    if missing:
        sys.exit("board_text.yaml keys with no box (deleted or misspelt): {}".format(missing))


# --- 4. motor IDs ------------------------------------------------------------

def motor_ids(patch, spec, report):
    old = list(range(1, spec.motors(BOARD) + 1))
    new = list(range(1, spec.motors(TARGET) + 1))
    for box in patch.boxes():
        if varname(box).startswith("motorid__") and "maximum" in box.raw:
            set_attr(box, "maximum", new[-1])
            report.add("motorid_max", "{} {} {} -> {}".format(varname(box), where(box), old[-1], new[-1]))
        if box.maxclass == "umenu":
            atoms = box.raw.get("items", [])
            labels = [a for a in atoms if a != ","]
            if labels == old + [255] and atoms.count(",") == len(labels) - 1:
                box.raw["items"] = items_from_labels(new + [255])
                report.add("motorid_umenu", where(box))


# --- 5. argument ranges ------------------------------------------------------

def arg_ranges(patch, spec, report):
    by_name = {}
    for address in spec.commands:
        by_name["arg__" + address.lstrip("/").replace("/", "_")] = address
    for address in spec.messages:
        by_name.setdefault("arg__" + address.lstrip("/").replace("/", "_"), address)
    for box in patch.boxes():
        m = ARG_RE.match(varname(box))
        if not m or box.maxclass not in ("number", "flonum"):
            continue
        address = by_name.get("arg__" + m.group(1))
        if address is None:
            report.add("arg_unknown", "{} {}".format(varname(box), where(box)))
            continue
        entry = spec.commands.get(address) or spec.messages[address]
        index = int(m.group(2))
        old_args, new_args = spec.args(entry, BOARD), spec.args(entry, TARGET)
        if index >= len(old_args) or index >= len(new_args):
            report.add("arg_index_out_of_range", "{} {}".format(varname(box), where(box)))
            continue
        old = allowed(old_args[index], BOARD)[:2]
        new = allowed(new_args[index], TARGET)[:2]
        if old == new or new[0] is None:
            continue
        if box.maxclass == "number":
            low, high = math.ceil(new[0]), math.floor(new[1])
        else:
            low, high = float(new[0]), float(new[1])
        was = (box.raw.get("minimum"), box.raw.get("maximum"))
        set_attr(box, "minimum", low)
        set_attr(box, "maximum", high)
        report.add("arg_range", "{} {} {} -> {}".format(varname(box), where(box), was, (low, high)))


# --- 6. subpatcher swap -----------------------------------------------------

def io_counts(sub):
    return (sorted(b.raw.get("index", 1) for b in sub.boxes.values() if b.maxclass == "inlet"),
            sorted(b.raw.get("index", 1) for b in sub.boxes.values() if b.maxclass == "outlet"))


def swap_subpatchers(patch, parts, report):
    donors = {varname(b): b for b in parts.boxes() if varname(b) in SUBPATCHER_SWAPS and b.sub}
    for name in SUBPATCHER_SWAPS:
        if name not in donors:
            sys.exit("the parts patch has no subpatcher with varname " + name)
    for box in patch.boxes():
        name = varname(box)
        if name not in SUBPATCHER_SWAPS:
            continue
        donor = donors[name]
        for key in ("numinlets", "numoutlets"):
            if box.raw.get(key) != donor.raw.get(key):
                sys.exit("{}: {} differs ({} vs {})".format(name, key, box.raw.get(key), donor.raw.get(key)))
        if io_counts(box.sub) != io_counts(donor.sub):
            sys.exit("{}: inlets / outlets inside differ".format(name))
        box.raw["patcher"] = donor.raw["patcher"]
        box.raw["text"] = donor.raw["text"]
        report.add("swapped_subpatcher", "{} {} -> {}".format(name, where(box), donor.raw["text"]))


# --- main --------------------------------------------------------------------

def generate(master, spec, table, parts_path, report):
    patch = maxpat.load(master)
    delete_only400(patch, report)
    patch = maxpat.Patch(patch.data)  # rebuild the index after the deletions
    common_rule(patch, report)
    apply_table(patch, table, report)
    motor_ids(patch, spec, report)
    arg_ranges(patch, spec, report)
    swap_subpatchers(patch, maxpat.load(parts_path), report)
    for box in patch.boxes():
        if varname(box).startswith("swap__servo_positions__"):
            report.add("not_swapped_servo_positions", where(box))
    return patch


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--master", default=str(REPO / "STEP400.maxpat"))
    parser.add_argument("--out", default=str(REPO / "dev" / "out" / "STEP800.maxpat"))
    parser.add_argument("--yaml", default=str(DEFAULT_YAML))
    parser.add_argument("--table", default=str(REPO / "dev" / "board_text.yaml"))
    parser.add_argument("--parts", default=str(REPO / "dev" / "parts" / "STEP800_parts.maxpat"))
    parser.add_argument("--verbose", action="store_true")
    options = parser.parse_args()
    table = yaml.safe_load(Path(options.table).read_text(encoding="utf-8"))
    report = Report()
    patch = generate(options.master, Spec(options.yaml), table, options.parts, report)
    out = Path(options.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    maxpat.write(out, patch)
    print("wrote", out)
    for key, n in report.counts.items():
        print("  {}: {}".format(key, n))
    if options.verbose:
        print("\n".join(report.lines))


if __name__ == "__main__":
    main()
