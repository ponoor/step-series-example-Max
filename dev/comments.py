"""Export every comment of a patch as a table. Never writes the patch.

    python dev/comments.py export STEP400.maxpat

and write the changed texts back, from a table of edits (YAML, a list of rows with
``path``, ``id``, ``kind`` (comment | umenu_items), ``old`` and ``new``)::

    python dev/comments.py import STEP400.maxpat claude_docs/e1b/comment_edits_STEP400.yaml

``import`` changes only the text of comments and the items of umenus. It refuses to
run when a row's ``old`` is not what the box holds now (a row whose ``new`` is already
in the box is skipped).
"""
import argparse
import json
import math
from pathlib import Path

import maxpat
from spec import REPO

MAX_DISTANCE = 300  # px between the edges of two boxes in the same patcher
MAX_ADDRESSES = 3


def addresses_of(box):
    """Addresses a box sends or routes."""
    if box.maxclass == "message":
        return [atoms[0] for _, atoms in maxpat.split_messages(box.text)
                if maxpat.is_address(atoms[0])]
    return [a for a in box.args if maxpat.is_address(a)]


def distance(a, b):
    """Gap between two patching rectangles (0 when they overlap)."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    dx = max(bx - (ax + aw), ax - (bx + bw), 0)
    dy = max(by - (ay + ah), ay - (by + bh), 0)
    return math.hypot(dx, dy)


def nearby(box):
    candidates = []
    for other in box.patcher.boxes.values():
        for address in addresses_of(other):
            gap = distance(box.rect, other.rect)
            if gap <= MAX_DISTANCE:
                candidates.append((gap, other.rect[1], other.rect[0], address))
    result = []
    for *_, address in sorted(candidates):
        if address not in result:
            result.append(address)
    return result[:MAX_ADDRESSES]


def export(patch):
    rows = []
    for patcher in patch.patchers.values():
        comments = [b for b in patcher.boxes.values() if b.maxclass == "comment"]
        comments.sort(key=lambda b: (b.rect[1], b.rect[0]))
        for box in comments:
            rows.append({"path": box.path, "id": box.id, "position": box.rect[:2],
                         "nearby": nearby(box), "text": box.text})
    return rows


def apply_edits(patch, rows):
    """Write the ``new`` of each row into the patch. Returns (changed, skipped)."""
    changed = skipped = 0
    seen = set()
    for row in rows:
        key = (row["path"], row["id"])
        if key in seen:
            raise SystemExit("two rows for {} {}".format(*key))
        seen.add(key)
        patcher = patch.patchers.get(row["path"])
        box = patcher.boxes.get(row["id"]) if patcher else None
        if box is None:
            raise SystemExit("no box {} {}".format(*key))
        field = {"comment": "text", "umenu_items": "items"}[row["kind"]]
        wanted = {"comment": "comment", "umenu_items": "umenu"}[row["kind"]]
        if box.maxclass != wanted:
            raise SystemExit("{} {} is a {}, not a {}".format(*key, box.maxclass, wanted))
        current = box.raw.get(field)
        if current == row["new"]:
            skipped += 1
            continue
        if current != row["old"]:
            raise SystemExit("{} {}: the box does not hold the old {} of the table".format(
                *key, field))
        box.raw[field] = row["new"]
        changed += 1
    return changed, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("action", choices=["export", "import"])
    parser.add_argument("patch")
    parser.add_argument("table", nargs="?", help="YAML table of edits (import)")
    parser.add_argument("--out", default=str(REPO / "claude_docs" / "e1a"))
    options = parser.parse_args()

    patch = maxpat.load(options.patch)  # raises on a duplicate id in one patcher
    if options.action == "import":
        import yaml
        rows = yaml.safe_load(Path(options.table).read_text(encoding="utf-8"))
        changed, skipped = apply_edits(patch, rows)
        maxpat.write(options.patch, patch)
        print("{}: {} changed, {} already new".format(options.patch, changed, skipped))
        return
    rows = export(patch)
    for row in rows:  # (path, id) must lead back to exactly this box
        box = patch.patchers[row["path"]].boxes[row["id"]]
        assert box.maxclass == "comment" and box.text == row["text"]
    keys = {(r["path"], r["id"]) for r in rows}
    assert len(keys) == len(rows)

    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = "comments_" + Path(options.patch).stem
    (out / (stem + ".json")).write_text(
        json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    lines = ["# comments: {}（{} 件）\n".format(patch.filename, len(rows)),
             "| パス | id | 位置 | 近くのアドレス | 本文 |", "|---|---|---|---|---|"]
    for r in rows:
        text = r["text"].replace("|", "\\|").replace("\r", "").replace("\n", "<br>")
        lines.append("| {} | {} | {:.0f},{:.0f} | {} | {} |".format(
            r["path"], r["id"], r["position"][0], r["position"][1],
            " ".join(r["nearby"]), text))
    (out / (stem + ".md")).write_text("\n".join(lines) + "\n", encoding="utf-8")
    ids = [r["id"] for r in rows]
    print("{}: {} comments, (path, id) unique; id alone unique: {}".format(
        stem, len(rows), len(set(ids)) == len(ids)))


if __name__ == "__main__":
    main()
