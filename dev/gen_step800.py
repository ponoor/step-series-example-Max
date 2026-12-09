"""Generate STEP800.maxpat from the STEP400 master (first version, E1-c 2.5).

    python dev/gen_step800.py [--master STEP400.maxpat] [--out dev/out/STEP800.maxpat]
                              (--out STEP800.maxpat replaces the shipped patch)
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
7. ``servorow__*``: a second row of the position list (the boxes of motor n for the
   motors the master lacks), copied below the first row; ``pak`` gets the extra inlets.
``appversion`` is the master's. The master is never written.
"""
import argparse
import copy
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
        if index >= len(new_args) or (index >= len(old_args) and not varname(box).startswith("arg__")):
            report.add("arg_index_out_of_range", "{} {}".format(varname(box), where(box)))
            continue
        # an argument the master lacks (the copies of the servo rows): always set the range
        old = allowed(old_args[index], BOARD)[:2] if index < len(old_args) else None
        new = allowed(new_args[index], TARGET)[:2]
        if old == new or new[0] is None:
            continue
        if box.maxclass == "number":
            low, high = math.ceil(new[0]), math.floor(new[1])
        else:
            low, high = float(new[0]), float(new[1])
        was = (box.raw.get("minimum"), box.raw.get("maximum"))
        if was == (low, high):
            continue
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


# --- 7. second row of the servo position list ------------------------------------

def rects_overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def servo_rows(patch, spec, report):
    """The master has one row (label + number box per motor) feeding ``servorow__pak``.
    For every motor the target board has more, copy the box pair of motor n - d (d =
    motors of the master) below the first row and wire it to the next inlet of the pak."""
    d = spec.motors(BOARD)
    extra = range(d + 1, spec.motors(TARGET) + 1)
    paks = [b for b in patch.boxes() if varname(b) == "servorow__pak"]
    if len(paks) != 1:
        sys.exit("expected one servorow__pak, found {}".format(len(paks)))
    pak = paks[0]
    patcher = pak.patcher
    labels = {varname(b): b for b in patcher.boxes.values() if varname(b).startswith("servorow__label__")}
    entry = spec.commands["/setTargetPositionList"]
    new_args = spec.args(entry, TARGET)
    taken = {int(b.id.split("-")[1]) for b in patcher.boxes.values() if re.fullmatch(r"obj-\d+", b.id)}
    next_id = max(taken) + 1
    rows = {}
    for k in range(1, d + 1):
        label = labels["servorow__label__{}".format(k)]
        number = next((b for b in patcher.boxes.values() if varname(b) == "arg__setTargetPositionList__{}".format(k - 1)), None)
        feed = [l for l in patcher.lines if l[0] == number.id and l[2] == pak.id]
        if number is None or len(feed) != 1:
            sys.exit("servo row {}: number box or its line to the pak not found".format(k))
        rows[k] = (label, number, feed[0])
    top = min(r[0].rect[1] for r in rows.values())
    bottom = max(r[1].rect[1] + r[1].rect[3] for r in rows.values())
    dy = (bottom - top) + 5
    added = []
    for n in extra:
        k = n - d
        label, number, line = rows[k]
        for src, new_text, new_name in ((label, "motor {}".format(n), "servorow__label__{}".format(n)),
                                        (number, None, "arg__setTargetPositionList__{}".format(n - 1))):
            raw = copy.deepcopy(src.raw)
            raw["id"] = "obj-{}".format(next_id)
            next_id += 1
            raw["patching_rect"][1] = src.rect[1] + dy
            if new_text is not None:
                raw["text"] = new_text
            else:
                low, high = allowed(new_args[n - 1], TARGET)[:2]
                raw["minimum"], raw["maximum"] = math.ceil(low), math.floor(high)
            raw["varname"] = new_name
            raw = dict(sorted(raw.items()))
            patcher.raw["boxes"].append({"box": raw})
            added.append(raw)
            report.add("servo_row_box", "{} [{}] {} at {}".format(patcher.path, raw["id"], new_name, raw["patching_rect"][:2]))
            if new_text is None:
                inlet = line[3] + (n - k)
                line_raw = copy.deepcopy(line[4])
                line_raw["source"] = [raw["id"], line[1]]
                line_raw["destination"] = [pak.id, inlet]
                patcher.raw["lines"].append({"patchline": line_raw})
                report.add("servo_row_line", "{} [{}] -> pak inlet {}".format(patcher.path, raw["id"], inlet))
    # the pak: one number per motor
    old_text = pak.raw["text"]
    count = len(old_text.split()) - 2
    pak.raw["text"] = old_text + " 0" * (spec.motors(TARGET) - count)
    pak.raw["numinlets"] = pak.raw["numinlets"] + (spec.motors(TARGET) - count)
    rect = pak.raw["patching_rect"]
    rect[2] = round(rect[2] * len(pak.raw["text"]) / len(old_text), 1)
    report.add("servo_row_pak", "{} [{}] '{}' numinlets {} width {}".format(patcher.path, pak.id, pak.raw["text"], pak.raw["numinlets"], rect[2]))
    # overlap with the boxes already there (the pak and the new boxes included)
    others = [b for b in patcher.boxes.values() if b.id != pak.id]
    for raw in added + [pak.raw]:
        for b in others:
            if b.raw is raw:
                continue
            if rects_overlap(raw["patching_rect"], b.rect):
                sys.exit("new box {} overlaps {}".format(raw["id"], b.describe()))
    for i, a in enumerate(added + [pak.raw]):
        for b in (added + [pak.raw])[i + 1:]:
            if rects_overlap(a["patching_rect"], b["patching_rect"]):
                sys.exit("new boxes {} and {} overlap".format(a["id"], b["id"]))


# --- main --------------------------------------------------------------------

def generate(master, spec, table, parts_path, report):
    patch = maxpat.load(master)
    delete_only400(patch, report)
    patch = maxpat.Patch(patch.data)  # rebuild the index after the deletions
    servo_rows(patch, spec, report)
    patch = maxpat.Patch(patch.data)  # and after the new boxes
    common_rule(patch, report)
    apply_table(patch, table, report)
    motor_ids(patch, spec, report)
    arg_ranges(patch, spec, report)
    swap_subpatchers(patch, maxpat.load(parts_path), report)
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
