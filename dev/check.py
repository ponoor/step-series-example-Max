"""Run every check on the three patches; exit 1 if one fails.

    python dev/check.py [--fix]

1. STEP400.maxpat, STEP800.maxpat and dev/parts/STEP800_parts.maxpat are written the
   way Max 9 writes them (dumps(load(f)) == f).
2. dev/lint.py on both boards (errors must be 0; notes, range rows and untraced
   values are only counted).
3. varname: no duplicate in a patcher, no numbered name such as ``x[1]``, and every
   mark listed in dev/varnames_STEP400.yaml and dev/board_text.yaml is in the master.
4. STEP800.maxpat equals what gen_step800.py makes from STEP400.maxpat (byte for byte).
5. The colour rule for comments (fix_colors.py changes nothing).

--fix first applies the colour rule to STEP400.maxpat (5) and regenerates STEP800.maxpat
(4), then checks. Nothing is committed.
"""
import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lint  # noqa: E402
import maxpat  # noqa: E402
from spec import DEFAULT_YAML, REPO, Spec  # noqa: E402

MASTER = REPO / "STEP400.maxpat"
GENERATED = REPO / "STEP800.maxpat"
PARTS = HERE / "parts" / "STEP800_parts.maxpat"
NUMBERED = re.compile(r"\[\d+\]$")
failures = []


def report(ok, title, detail=""):
    print("{} {}{}".format("ok  " if ok else "FAIL", title, " " + detail if detail else ""))
    if not ok:
        failures.append(title)


def run(script, *args):
    return subprocess.run([sys.executable, str(HERE / script), *args],
                          capture_output=True, text=True, cwd=str(REPO))


def check_format():
    for path in (MASTER, GENERATED, PARTS):
        text = path.read_text(encoding="utf-8")
        same = maxpat.dumps(maxpat.load(path).data) == text
        report(same, "format: {} is written as Max 9 writes it".format(path.name),
               "" if same else "(open and save in Max 9, or run the scripts)")


def check_lint():
    spec = Spec(DEFAULT_YAML)
    allow = yaml.safe_load((HERE / "lint_allow.yaml").read_text(encoding="utf-8")) or []
    for board, path in (("STEP400", MASTER), ("STEP800", GENERATED)):
        result = lint.lint(maxpat.load(path), spec, board, allow)
        errors = [f for f in result["findings"] if f["level"] == "error"]
        notes = sum(f["level"] == "note" for f in result["findings"])
        ranges = sum(v["verdict"] not in ("ok", "id", "unknown") for v in result["values"])
        report(not errors, "lint {}: errors {}".format(board, len(errors)),
               "(notes {}, range rows not ok {}, untraced {})".format(notes, ranges, len(result["untraced"])))
        for f in errors[:10]:
            print("     ", f)


def check_varnames():
    master = maxpat.load(MASTER)
    problems = []
    for path in (MASTER, GENERATED):
        patch = maxpat.load(path)
        for patcher in patch.patchers.values():
            seen = {}
            for box in patcher.boxes.values():
                name = box.raw.get("varname")
                if not name:
                    continue
                if NUMBERED.search(name):
                    problems.append("{}: numbered name {} in {} [{}]".format(path.name, name, patcher.path, box.id))
                if name in seen:
                    problems.append("{}: {} twice in {} ({}, {})".format(path.name, name, patcher.path, seen[name], box.id))
                seen[name] = box.id
    manual = yaml.safe_load((HERE / "varnames_STEP400.yaml").read_text(encoding="utf-8"))
    for group in manual.values():
        for path, boxes in group.items():
            for id_, name in boxes.items():
                box = master.patchers[path].boxes.get(id_) if path in master.patchers else None
                if box is None or box.raw.get("varname") != name:
                    problems.append("mark {} missing at {} [{}]".format(name, path, id_))
    table = yaml.safe_load((HERE / "board_text.yaml").read_text(encoding="utf-8"))
    names = {b.raw.get("varname") for b in master.boxes()}
    for key in table:
        if key not in names:
            problems.append("board_text.yaml key {} is not in the master".format(key))
    report(not problems, "varname: unique, unnumbered, all marks present")
    for p in problems[:20]:
        print("     ", p)


def check_generated():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "STEP800.maxpat"
        r = run("gen_step800.py", "--out", str(out))
        if r.returncode != 0:
            report(False, "generated: gen_step800.py failed", r.stderr.strip()[-300:])
            return
        same = out.read_bytes() == GENERATED.read_bytes()
    report(same, "generated: STEP800.maxpat equals the output of gen_step800.py",
           "" if same else "(STEP400.maxpat was changed and STEP800.maxpat not generated: run with --fix)")


def check_colors():
    r = run("fix_colors.py", str(MASTER), "--dry-run")
    # the line says "N headings, M sentences would change": ours is the rule applied
    # to a patch where the rule already holds, so compare with the file after the rule
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "STEP400.maxpat"
        copy.write_bytes(MASTER.read_bytes())
        run("fix_colors.py", str(copy))
        same = copy.read_bytes() == MASTER.read_bytes()
    report(r.returncode == 0 and same, "colors: comments follow the colour rule",
           "" if same else "(run with --fix)")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fix", action="store_true", help="apply the colour rule and regenerate STEP800.maxpat first")
    options = parser.parse_args()
    if options.fix:
        r = run("fix_colors.py", str(MASTER))
        print(r.stdout.strip())
        r = run("gen_step800.py", "--out", str(GENERATED))
        print(r.stdout.splitlines()[0] if r.stdout else r.stderr)
        if r.returncode != 0:
            sys.exit(r.stderr)
    check_format()
    check_lint()
    check_varnames()
    check_generated()
    check_colors()
    if failures:
        print("\n{} check(s) failed".format(len(failures)))
        sys.exit(1)
    print("\nall checks passed")


if __name__ == "__main__":
    main()
