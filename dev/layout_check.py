"""Check that two versions of a patcher differ only in allowed ways.

    python dev/layout_check.py OLD.maxpat NEW.maxpat [--allow key,key,...]

OLD and NEW may also be ``git:REV:PATH``. Reports whether every box keeps its
``patching_rect`` and every ``patchline`` is unchanged, whether any box was added
or removed, and lists the box attributes that differ (outside the allowed ones).
Exit status 1 when the layout, the lines or the set of boxes differ, or when a
box attribute outside ``--allow`` differs.
"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import maxpat  # noqa: E402

DEFAULT_ALLOW = "text,items,minimum,maximum,textcolor,varname,bgcolor,linecount"


def load(spec):
    if spec.startswith("git:"):
        _, rev, path = spec.split(":", 2)
        text = subprocess.run(["git", "show", "{}:{}".format(rev, path)], check=True,
                              capture_output=True, text=True).stdout
        return maxpat.load_text(text, path)
    return maxpat.load(spec)


def compare(old, new, allow):
    problems = []
    changed = {}
    if set(old.patchers) != set(new.patchers):
        problems.append("patcher paths differ")
    for path, op in old.patchers.items():
        np_ = new.patchers.get(path)
        if np_ is None:
            continue
        if list(op.boxes) != list(np_.boxes):
            problems.append("{}: box ids differ (added {}, removed {})".format(
                path, sorted(set(np_.boxes) - set(op.boxes)), sorted(set(op.boxes) - set(np_.boxes))))
        old_lines = [json.dumps(l[4], sort_keys=True) for l in op.lines]
        new_lines = [json.dumps(l[4], sort_keys=True) for l in np_.lines]
        if old_lines != new_lines:
            problems.append("{}: lines differ".format(path))
        for bid, ob in op.boxes.items():
            nb = np_.boxes.get(bid)
            if nb is None:
                continue
            if ob.raw.get("patching_rect") != nb.raw.get("patching_rect"):
                problems.append("{} [{}]: patching_rect differs".format(path, bid))
            if ob.raw.get("presentation_rect") != nb.raw.get("presentation_rect"):
                problems.append("{} [{}]: presentation_rect differs".format(path, bid))
            keys = (set(ob.raw) | set(nb.raw)) - {"patcher"}
            for k in sorted(keys):
                if ob.raw.get(k) != nb.raw.get(k):
                    changed.setdefault(k, []).append("{} [{}]".format(path, bid))
                    if k not in allow:
                        problems.append("{} [{}]: attribute {} differs".format(path, bid, k))
    return problems, changed


if __name__ == "__main__":
    args = sys.argv[1:]
    allow = DEFAULT_ALLOW
    if "--allow" in args:
        i = args.index("--allow")
        allow = args[i + 1]
        del args[i:i + 2]
    if len(args) != 2:
        sys.exit(__doc__)
    problems, changed = compare(load(args[0]), load(args[1]), set(allow.split(",")))
    for k, v in sorted(changed.items()):
        print("changed {:<12} {} boxes".format(k, len(v)))
    for p in problems:
        print("PROBLEM:", p)
    print("OK: layout, lines and box set unchanged" if not problems else "NOT OK")
    sys.exit(1 if problems else 0)
