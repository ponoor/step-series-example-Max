"""Draw the patchers that differ between two versions of a .maxpat as SVG figures.

    python dev/preview.py FILE.maxpat --compare REF_OR_FILE --out DIR [--label NAME]
                              [--only PATH_PREFIX ...]

FILE is the new version. ``--compare`` is the old one: a file, ``git:REV:PATH`` or a git
revision (then the same path as FILE, relative to the repository, is read from it).
One SVG per patcher that has an added, removed, changed or moved box, or a changed line,
is written to DIR as ``<label>__<patcher path>.svg`` (label: the stem of FILE).

Each box is a rectangle at its ``patching_rect`` with its text (cut when long); lines are
drawn from the outlet to the inlet. Added: green. Changed (anything but the position):
orange; the old text is in the list at the top and in the tooltip. Removed: red, dotted,
at the old place. Moved: the old place is a faint dotted rectangle. Hidden boxes: grey,
dotted. Lines: added green, removed red dotted, the others grey.

Standard library only. Never writes the patchers.
"""
import argparse
import html
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import maxpat  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HEADER = 20  # line height of the list at the top

COLORS = {
    "same": ("#ffffff", "#888888", None),
    "added": ("#c9f2c9", "#1f9d1f", None),
    "changed": ("#ffe1b5", "#e07b00", None),
    "removed": ("#ffffff", "#d02020", "4,3"),
    "hidden": ("#f0f0f0", "#999999", "2,3"),
}


def load(spec, new_file):
    if Path(spec).exists():
        return maxpat.load(spec)
    if spec.startswith("git:"):
        _, rev, path = spec.split(":", 2)
    else:
        rev, path = spec, str(Path(new_file).resolve().relative_to(REPO))
    text = subprocess.run(["git", "show", "{}:{}".format(rev, path)], check=True, cwd=REPO,
                          capture_output=True, text=True).stdout
    return maxpat.load_text(text, path)


def attrs(box):
    return {k: v for k, v in box.raw.items() if k not in ("patcher", "patching_rect")}


def line_key(raw):
    return json.dumps(raw, sort_keys=True)


def classify(old, new):
    """(added, removed, changed {id: old box}, moved {id: old rect}, added lines, removed lines)"""
    added = [b for i, b in new.boxes.items() if i not in old.boxes] if old else list(new.boxes.values())
    removed = [b for i, b in old.boxes.items() if i not in new.boxes] if old else []
    changed, moved = {}, {}
    if old:
        for i, nb in new.boxes.items():
            ob = old.boxes.get(i)
            if ob is None:
                continue
            if attrs(ob) != attrs(nb):
                changed[i] = ob
            if ob.rect != nb.rect:
                moved[i] = ob.rect
    old_lines = {line_key(l[4]): l for l in old.lines} if old else {}
    new_lines = {line_key(l[4]): l for l in new.lines}
    added_lines = [l for k, l in new_lines.items() if k not in old_lines]
    removed_lines = [l for k, l in old_lines.items() if k not in new_lines]
    return added, removed, changed, moved, added_lines, removed_lines


def esc(text):
    return html.escape(text, quote=True)


def wrap(text, cols, rows):
    text = " ".join(text.split())
    out = []
    while text and len(out) < rows:
        out.append(text[:cols])
        text = text[cols:]
    if text and out:
        out[-1] = out[-1][:-1] + "…"
    return out


def label(box):
    if box.text:
        return box.text
    if box.maxclass == "message":
        return ""
    return box.maxclass


def draw_box(out, box, state, hidden):
    x, y, w, h = box.rect
    fill, stroke, dash = COLORS[state if state != "same" or not hidden else "hidden"]
    if hidden and state == "same":
        fill, stroke, dash = COLORS["hidden"]
    sw = 1.6 if state in ("added", "changed", "removed") else 1
    extra = ' stroke-dasharray="{}"'.format(dash) if dash else ""
    title = "{} {} {}".format(box.id, box.maxclass, label(box))
    out.append('<g><title>{}</title><rect x="{:.1f}" y="{:.1f}" width="{:.1f}" height="{:.1f}" fill="{}" '
               'stroke="{}" stroke-width="{}"{}/>'.format(esc(title), x, y, w, h, fill, stroke, sw, extra))
    cols = max(1, int((w - 6) / 5.6))
    rows = max(1, int((h - 2) / 11))
    for n, part in enumerate(wrap(label(box), cols, rows)):
        out.append('<text x="{:.1f}" y="{:.1f}" font-size="10" fill="#222">{}</text>'.format(
            x + 3, y + 11 + 11 * n, esc(part)))
    out.append("</g>")


def anchor(box, index, count, bottom):
    x, y, w, h = box.rect
    count = max(count, 1)
    px = x + 3.5 + (index * (w - 7) / (count - 1) if count > 1 else (w - 7) / 2)
    return px, (y + h if bottom else y)


def draw_line(out, patcher_new, patcher_old, line, kind):
    s, so, d, di, _ = line

    def find(i):
        for p in (patcher_new, patcher_old):
            if p is not None and i in p.boxes:
                return p.boxes[i]
        return None

    sb, db = find(s), find(d)
    if sb is None or db is None:
        return
    x1, y1 = anchor(sb, so, sb.raw.get("numoutlets", 1), True)
    x2, y2 = anchor(db, di, db.raw.get("numinlets", 1), False)
    color, dash = {"added": ("#1f9d1f", ""), "removed": ("#d02020", ' stroke-dasharray="4,3"'),
                   "same": ("#9a9a9a", "")}[kind]
    out.append('<line x1="{:.1f}" y1="{:.1f}" x2="{:.1f}" y2="{:.1f}" stroke="{}" stroke-width="{}"{}/>'.format(
        x1, y1, x2, y2, color, 1.6 if kind != "same" else 1, dash))


def render(path, new, old, label_name, report_lines):
    added, removed, changed, moved, added_lines, removed_lines = classify(old, new)
    boxes = list(new.boxes.values()) + (removed if old else [])
    rects = [b.rect for b in boxes] + list(moved.values())
    if not rects:
        return None
    x0 = min(0, min(r[0] for r in rects)) - 10
    y0 = min(0, min(r[1] for r in rects)) - 10
    x1 = max(r[0] + r[2] for r in rects) + 20
    y1 = max(r[1] + r[3] for r in rects) + 20
    head = ["{}  ({})".format(path, label_name)]
    head.append("legend: green = added, orange = changed, red dotted = removed, faint dotted = old place of a moved box, "
                "grey dotted = hidden box")
    for b in added:
        head.append("+ {} {}".format(b.id, label(b) or b.maxclass))
    for i, ob in changed.items():
        nb = new.boxes[i]
        what = []
        if ob.text != nb.text:
            what.append('text "{}" -> "{}"'.format(ob.text, nb.text))
        for k in sorted(set(attrs(ob)) | set(attrs(nb))):
            if k != "text" and attrs(ob).get(k) != attrs(nb).get(k):
                what.append("{}: {} -> {}".format(k, attrs(ob).get(k), attrs(nb).get(k)))
        head.append("~ {} {}: {}".format(i, nb.maxclass, "; ".join(what)))
    for b in removed:
        head.append("- {} {}".format(b.id, label(b) or b.maxclass))
    for i, r in moved.items():
        head.append("> {} moved {} -> {}".format(i, [round(v) for v in r[:2]], [round(v) for v in new.boxes[i].rect[:2]]))
    for l in added_lines:
        head.append("+ line {}:{} -> {}:{}".format(l[0], l[1], l[2], l[3]))
    for l in removed_lines:
        head.append("- line {}:{} -> {}:{}".format(l[0], l[1], l[2], l[3]))
    head = [h if len(h) < 220 else h[:217] + "..." for h in head]
    top = HEADER * (len(head) + 1)
    width = max(x1 - x0, 900)
    height = (y1 - y0) + top
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="{:.0f}" height="{:.0f}" viewBox="{:.0f} {:.0f} {:.0f} {:.0f}" '
           'font-family="Helvetica, Arial, sans-serif">'.format(width, height, x0, y0 - top, width, height),
           '<rect x="{:.0f}" y="{:.0f}" width="{:.0f}" height="{:.0f}" fill="#fcfcfc"/>'.format(x0, y0 - top, width, height)]
    for n, h in enumerate(head):
        out.append('<text x="{:.0f}" y="{:.0f}" font-size="{}" font-weight="{}" fill="#333">{}</text>'.format(
            x0 + 6, y0 - top + HEADER * (n + 1) - 4, 13 if n == 0 else 11, "bold" if n == 0 else "normal", esc(h)))
    out.append('<line x1="{:.0f}" y1="{:.0f}" x2="{:.0f}" y2="{:.0f}" stroke="#bbb"/>'.format(x0, y0, x0 + width, y0))
    # old places of moved boxes
    for i, r in moved.items():
        out.append('<rect x="{:.1f}" y="{:.1f}" width="{:.1f}" height="{:.1f}" fill="none" stroke="#aaa" '
                   'stroke-dasharray="2,3"/>'.format(*r))
        nb = new.boxes[i]
        out.append('<line x1="{:.1f}" y1="{:.1f}" x2="{:.1f}" y2="{:.1f}" stroke="#bbb" stroke-dasharray="2,3"/>'.format(
            r[0] + r[2] / 2, r[1] + r[3] / 2, nb.rect[0] + nb.rect[2] / 2, nb.rect[1] + nb.rect[3] / 2))
    added_keys = {line_key(l[4]) for l in added_lines}
    for l in new.lines:
        draw_line(out, new, old, l, "added" if line_key(l[4]) in added_keys else "same")
    for l in removed_lines:
        draw_line(out, new, old, l, "removed")
    added_ids = {b.id for b in added}
    for b in new.boxes.values():
        state = "added" if b.id in added_ids else "changed" if b.id in changed else "same"
        draw_box(out, b, state, bool(b.raw.get("hidden")))
    for b in removed:
        draw_box(out, b, "removed", False)
    out.append("</svg>")
    report_lines.append("{}: +{} ~{} -{} >{} lines +{} -{}".format(
        path, len(added), len(changed), len(removed), len(moved), len(added_lines), len(removed_lines)))
    return "\n".join(out)


def file_name(label_name, path):
    stem = path.strip("/").replace("/", "__").replace("&", "_and_").replace(" ", "_") or "root"
    return "{}__{}.svg".format(label_name, stem)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("file")
    parser.add_argument("--compare", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--label", default=None)
    parser.add_argument("--only", action="append", default=None,
                        help="only patchers whose path starts with this (may be repeated)")
    options = parser.parse_args()
    new = maxpat.load(options.file)
    old = load(options.compare, options.file)
    label_name = options.label or Path(options.file).stem
    out_dir = Path(options.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = []
    for path, patcher in new.patchers.items():
        if options.only and not any(path.startswith(o) for o in options.only):
            continue
        before = old.patchers.get(path)
        added, removed, changed, moved, al, rl = classify(before, patcher)
        if not (added or removed or changed or moved or al or rl):
            continue
        svg = render(path, patcher, before, label_name, report)
        if svg:
            (out_dir / file_name(label_name, path)).write_text(svg, encoding="utf-8")
    for path in old.patchers:  # patchers that no longer exist
        if path not in new.patchers:
            report.append("{}: removed patcher (no figure)".format(path))
    print("\n".join(report) if report else "no differences")


if __name__ == "__main__":
    main()
