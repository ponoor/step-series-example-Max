"""Add scripting names (varname) to the boxes of the STEP400 master.

    python dev/fix_varnames.py --board STEP400 STEP400.maxpat [--dry-run] [--table OUT.yaml]

* ``arg__<address>__<n>``: a number box, toggle or menu whose value reaches argument n
  (0 is the first argument, the motor ID in most commands) of a command; when a box
  feeds several arguments, the lowest index is used; the address without its leading ``/``, inner ``/``
  as ``_`` (``arg__setDec__1``). A second box for the same argument in a patcher gets
  ``__b``, ``__c``... in reading order. Boxes that feed only a motor ID, constants in
  message boxes, boxes of a parameter (``saved_attribute_attributes``) and boxes that
  already have a varname are left alone.
* ``only400__*`` and ``swap__*``: from varnames_STEP400.yaml.
Names are unique inside one patcher.
"""
import argparse
from pathlib import Path

import yaml

import lint
import maxpat
from spec import DEFAULT_YAML, Spec

MANUAL_FILE = Path(__file__).with_name("varnames_STEP400.yaml")
SUFFIXES = "bcdefghijklmnopqrstuvwxyz"


def arg_name(address, index):
    return "arg__{}__{}".format(address.lstrip("/").replace("/", "_"), index)


def plan(patch, spec, board):
    sends, _ = lint.collect_sends(patch)
    rows, _ = lint.check_values(patch, sends, spec, board)
    manual = yaml.safe_load(MANUAL_FILE.read_text(encoding="utf-8"))
    names, kept, skipped, multi = {}, [], [], []
    for group in manual.values():
        for path, boxes in group.items():
            for id_, name in boxes.items():
                box = patch.patchers[path].boxes[id_]
                if "varname" in box.raw:
                    kept.append((path, id_, box.raw["varname"]))
                    continue
                names[(path, id_)] = name

    targets = {}
    for row in rows:
        if row["maxclass"].startswith("message"):
            continue
        command = spec.commands[row["address"]]
        args = spec.args(command, board)
        arg_names = [a["name"] for a in args]
        index = arg_names.index(row["arg"]) if row["arg"] in arg_names else None
        if index is None:
            continue
        targets.setdefault((row["path"], row["id"]), []).append(
            (row["address"], index, args[index].get("use") == "motorID"))
    wanted = {}
    for (path, id_), items in targets.items():
        box = patch.patchers[path].boxes[id_]
        if (path, id_) in names:
            continue
        if "varname" in box.raw:
            kept.append((path, id_, box.raw["varname"]))
            continue
        if "saved_attribute_attributes" in box.raw:
            skipped.append((path, id_, "parameter box"))
            continue
        items = [t for t in items if not t[2]]
        if not items:
            continue  # only a motor ID
        distinct = sorted(dict.fromkeys((a, i) for a, i, _ in items), key=lambda t: (t[1], t[0]))
        if len(distinct) > 1:
            multi.append((path, id_, distinct))
        wanted[(path, id_)] = arg_name(*distinct[0])
    # unique inside a patcher: reading order gets the plain name
    used = {}
    for (path, id_), name in sorted(wanted.items(), key=lambda kv: (
            kv[0][0], patch.patchers[kv[0][0]].boxes[kv[0][1]].rect[1],
            patch.patchers[kv[0][0]].boxes[kv[0][1]].rect[0])):
        n = used.setdefault((path, name), 0)
        used[(path, name)] = n + 1
        names[(path, id_)] = name if n == 0 else "{}__{}".format(name, SUFFIXES[n - 1])
    return names, kept, skipped, multi


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--board", required=True, choices=["STEP400", "STEP800"])
    parser.add_argument("patch")
    parser.add_argument("--yaml", default=str(DEFAULT_YAML))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--table")
    options = parser.parse_args()
    patch = maxpat.load(options.patch)
    names, kept, skipped, multi = plan(patch, Spec(options.yaml), options.board)
    seen = {}
    for (path, id_), name in names.items():
        if (path, name) in seen:
            raise SystemExit("duplicate varname {} in {}".format(name, path))
        seen[(path, name)] = id_
    for (path, id_), name in names.items():
        patch.patchers[path].boxes[id_].set("varname", name)
    if options.table:
        rows = [{"path": p, "id": i, "varname": n,
                 "box": patch.patchers[p].boxes[i].describe()} for (p, i), n in sorted(names.items())]
        Path(options.table).write_text(yaml.safe_dump(
            {"added": rows, "already_had_varname": [list(k) for k in kept],
             "skipped": [list(s) for s in skipped],
             "feeds_several_arguments": [[p, i, [list(t) for t in ts]] for p, i, ts in multi]},
            allow_unicode=True, sort_keys=False, width=100000), encoding="utf-8")
    if not options.dry_run:
        maxpat.write(options.patch, patch)
    print("{} varnames {}; {} kept, {} skipped, {} feed several arguments".format(
        len(names), "would be added" if options.dry_run else "added", len(kept), len(skipped), len(multi)))


if __name__ == "__main__":
    main()
