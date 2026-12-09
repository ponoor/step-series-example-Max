"""Compare STEP400/STEP800 and STEP800 HEAD/working tree. Never writes a patch.

    python dev/diff_boards.py
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

import maxpat
from spec import REPO

# attributes compared besides the text (position and size are only counted)
ATTRIBUTES = ("maxclass", "minimum", "maximum", "items", "hidden", "bgcolor", "textcolor",
              "fontsize", "fontface", "bubble", "bubbleside", "hint", "varname",
              "setminmax", "setstyle", "numinlets", "numoutlets")
BOARD_RE = re.compile(r"STEP[48]00")
NETWORK_RE = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b|\b50[01]\d\d\b")


def by_name(text):
    """Text with the board name and IP / port numbers replaced by placeholders."""
    return NETWORK_RE.sub("{NET}", BOARD_RE.sub("STEP{N}", " ".join(text.split())))


def path_key(path):
    return BOARD_RE.sub("STEP{N}", path)


def signature(box):
    return (box.maxclass, by_name(box.text))


def far(a, b):
    return abs(a.rect[0] - b.rect[0]) + abs(a.rect[1] - b.rect[1])


def match(left, right):
    """Pair the boxes of two patchers: {left id: right id}."""
    pairs = {}
    free_l = dict(left.boxes)
    free_r = dict(right.boxes)

    def take(a, b):
        pairs[a.id] = b.id
        del free_l[a.id]
        del free_r[b.id]

    def pass_(condition):
        options = sorted(
            ((far(a, b), a.id != b.id, a.id, b.id) for a in free_l.values()
             for b in free_r.values() if condition(a, b)))
        for _, _, i, j in options:
            if i in free_l and j in free_r:
                take(free_l[i], free_r[j])

    # 1. same id and same content, 2. same content, 3. same id and class,
    # 4. same class at (nearly) the same place
    pass_(lambda a, b: a.id == b.id and signature(a) == signature(b) and a.text)
    pass_(lambda a, b: signature(a) == signature(b) and a.text)
    pass_(lambda a, b: a.id == b.id and a.maxclass == b.maxclass and far(a, b) < 60)
    pass_(lambda a, b: a.maxclass == b.maxclass and far(a, b) < 12)
    pass_(lambda a, b: a.id == b.id and a.maxclass == b.maxclass)
    return pairs


def brief(box):
    return {"id": box.id, "maxclass": box.maxclass, "text": " ".join(box.text.split()),
            "position": box.rect[:2]}


def compare(left, right):
    lpaths = {path_key(p): p for p in left.patchers}
    rpaths = {path_key(p): p for p in right.patchers}
    result = {"only_left_patchers": [lpaths[k] for k in lpaths if k not in rpaths],
              "only_right_patchers": [rpaths[k] for k in rpaths if k not in lpaths],
              "patchers": []}
    for key, lpath in lpaths.items():
        if key not in rpaths:
            continue
        a, b = left.patchers[lpath], right.patchers[rpaths[key]]
        pairs = match(a, b)
        entry = {"path": key, "renamed": [], "changed": [], "moved": 0,
                 "only_left": [brief(x) for i, x in a.boxes.items() if i not in pairs],
                 "only_right": [brief(x) for i, x in b.boxes.items()
                                if i not in pairs.values()]}
        for i, j in pairs.items():
            x, y = a.boxes[i], b.boxes[j]
            differences = {}
            if x.text != y.text:
                if by_name(x.text) == by_name(y.text):
                    entry["renamed"].append({"id": i, "left": x.text, "right": y.text})
                else:
                    differences["text"] = [x.text, y.text]
            for name in ATTRIBUTES:
                if x.raw.get(name) != y.raw.get(name):
                    differences[name] = [x.raw.get(name), y.raw.get(name)]
            if differences:
                entry["changed"].append({"left": brief(x), "right": brief(y),
                                         "differences": differences})
            if x.rect != y.rect:
                entry["moved"] += 1
        llines = {(s, o, d, i) for s, o, d, i, _ in a.lines}
        rlines = {(s, o, d, i) for s, o, d, i, _ in b.lines}
        mapped = {(pairs.get(s), o, pairs.get(d), i): (s, o, d, i) for s, o, d, i in llines}

        def label(patcher, line):
            s, o, d, i = line
            return "{} [{}] -> {} [{}]".format(
                patcher.boxes[s].describe().split(" [", 1)[1][:-1], o,
                patcher.boxes[d].describe().split(" [", 1)[1][:-1], i)

        entry["lines_only_left"] = sorted(label(a, v) for k, v in mapped.items() if k not in rlines)
        entry["lines_only_right"] = sorted(label(b, l) for l in rlines if l not in mapped)
        result["patchers"].append(entry)
    return result


def totals(result):
    keys = ("renamed", "changed", "only_left", "only_right",
            "lines_only_left", "lines_only_right")
    total = {k: sum(len(p[k]) for p in result["patchers"]) for k in keys}
    total["moved"] = sum(p["moved"] for p in result["patchers"])
    return total


def cell(value):
    return str(value).replace("|", "\\|").replace("\r", "").replace("\n", " ")[:160]


def markdown(title, left_name, right_name, result):
    out = ["## {}\n".format(title),
           "left = {}、right = {}\n".format(left_name, right_name),
           "合計: {}\n".format(totals(result)),
           "left だけのパッチャー: {}".format(result["only_left_patchers"] or "なし"),
           "right だけのパッチャー: {}\n".format(result["only_right_patchers"] or "なし"),
           "| パス | (a)名前 | (c)違い | left だけ | right だけ | 結線 left/right | 位置 |",
           "|---|---|---|---|---|---|---|"]
    for p in result["patchers"]:
        out.append("| {} | {} | {} | {} | {} | {}/{} | {} |".format(
            p["path"], len(p["renamed"]), len(p["changed"]), len(p["only_left"]),
            len(p["only_right"]), len(p["lines_only_left"]), len(p["lines_only_right"]),
            p["moved"]))
    for p in result["patchers"]:
        if not any(p[k] for k in ("renamed", "changed", "only_left", "only_right",
                                  "lines_only_left", "lines_only_right")):
            continue
        out.append("\n### {}\n".format(p["path"]))
        for r in p["renamed"]:
            out.append("- (a) {}: `{}` → `{}`".format(r["id"], cell(r["left"]), cell(r["right"])))
        for side, label in (("only_left", "(b) left だけ"), ("only_right", "(b) right だけ")):
            for b in p[side]:
                out.append("- {} {} {} `{}`".format(label, b["id"], b["maxclass"], cell(b["text"])))
        for c in p["changed"]:
            what = "; ".join("{}: `{}` → `{}`".format(k, cell(v[0]), cell(v[1]))
                             for k, v in c["differences"].items())
            out.append("- (c) {} `{}` — {}".format(c["left"]["id"], cell(c["left"]["text"]), what))
        for side, label in (("lines_only_left", "結線 left だけ"), ("lines_only_right", "結線 right だけ")):
            for line in p[side]:
                out.append("- {}: {}".format(label, cell(line)))
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--step400", default=str(REPO / "STEP400.maxpat"))
    parser.add_argument("--step800", default=str(REPO / "STEP800.maxpat"))
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--out", default=str(REPO / "claude_docs" / "e1a"))
    options = parser.parse_args()

    step400 = maxpat.load(options.step400)
    step800 = maxpat.load(options.step800)
    committed = maxpat.load_text(subprocess.check_output(
        ["git", "show", options.ref + ":STEP800.maxpat"], cwd=str(REPO)).decode("utf-8"))
    pairs = [
        ("boards", "STEP400 と STEP800（作業ツリー）", "STEP400", "STEP800", step400, step800),
        ("step800_uncommitted", "STEP800 の {} と作業ツリー".format(options.ref),
         "STEP800 " + options.ref, "STEP800 作業ツリー", committed, step800),
    ]
    data, parts = {}, ["# diff_boards\n"]
    for key, title, left_name, right_name, left, right in pairs:
        data[key] = compare(left, right)
        parts.append(markdown(title, left_name, right_name, data[key]))
        print(key, totals(data[key]))
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "diff_boards.json").write_text(
        json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "diff_boards.md").write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    main()
