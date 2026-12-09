"""Generate the Reference tab (every command of the board) from spec/osc-commands.yaml.

    python dev/gen_reference.py [--board STEP400|STEP800|both] [--out dev/out]

Writes ``Reference_<board>.maxpat``: a stand-alone patcher with the content of the
future "Reference" subpatcher. For each group of the YAML (in its order):

* a heading, and a message box that opens the reference page of the group in the
  browser (``; max launchbrowser URL``);
* for each command of the board: a button that opens the page of the command, a message
  box with the default arguments (the initial value of the setting when the argument
  has one, else 0 when it is allowed, else the lowest allowed value; motor ID 1) connected to
  ``s toSTEP400``, and a comment with the name, type, range and unit of each argument.

On the right: ``r fromSTEP400`` into ``route`` objects (one per group of replies, at most
ROUTE_MAX addresses each); each reply goes to a message box ``set $1 $2 ...`` that
shows the arguments. Only standard objects (no js, no v8). Comments set no colours.
"""
import argparse
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import maxpat  # noqa: E402
from spec import DEFAULT_YAML, REPO, Spec, allowed  # noqa: E402

# The site is not public yet: change the base here only.
DOCS_BASE = "https://ponoor.com/docs/step-series/en/reference/"

APPVERSION = {"major": 9, "minor": 1, "revision": 4, "architecture": "x64", "modernui": 1}
ROUTE_MAX = 8
COLUMNS = 3
CHAR_W = 6.1        # px per character (Arial 12)
LINE_H = 14.0
COMMENT_W = 440.0
BLOCK_GAP = 40.0
ROW_GAP = 8.0


# --- text helpers -------------------------------------------------------------

def link(page, address=None):
    url = DOCS_BASE + page + "/"
    if address:
        url += "#" + address.strip("/").replace("/", "-").lower()
    return url


def number_text(value, kind):
    if kind == "float":
        value = float(value)
        return "{}.".format(int(value)) if value.is_integer() else repr(value)
    if kind == "string":
        return str(value)
    return str(int(round(float(value))))


def default_arg(arg, board, settings):
    """Text of the default of one argument in the message box."""
    kind = arg.get("type", "int")
    low, high, extra = allowed(arg, board)
    if arg.get("name") == "motorID" or arg.get("use") == "motorID":
        return "1"
    value = None
    setting = settings.get(arg.get("setting"))
    if setting is not None:
        value = setting.get("default")
        if isinstance(value, dict):
            value = value.get(board)
        if isinstance(value, (list, dict)) or isinstance(value, bool) and kind == "string":
            value = None
        if isinstance(value, bool):
            value = int(value)
    if value is None:
        if kind == "string":
            return "test"
        # 0 when it is allowed (a safe value to send), else the lowest allowed value
        value = 0 if low is None or low <= 0 <= high else low
    if kind != "string" and low is not None and not (low <= value <= high):
        value = low
    return number_text(value, kind)


def range_text(arg, board):
    low, high, extra = allowed(arg, board)
    if low is None:
        return ""
    if arg.get("type") == "bool":
        return "0 or 1"
    fmt = lambda v: number_text(v, "float" if arg.get("type") == "float" else "int")  # noqa: E731
    text = "{} to {}".format(fmt(low).rstrip("."), fmt(high).rstrip(".")) if arg.get("type") == "float" \
        else "{} to {}".format(fmt(low), fmt(high))
    if extra:
        text += " or {} (all)".format(extra[0])
    return text


def arg_line(arg, board):
    parts = [arg.get("type", "int")]
    r = range_text(arg, board)
    if r:
        parts.append(r)
    line = "{} ({})".format(arg["name"], " ".join(parts))
    if arg.get("unit"):
        line += " [{}]".format(arg["unit"])
    return line


def text_lines(text, width):
    chars = max(1, int(width / CHAR_W))
    return sum(max(1, math.ceil(len(part) / chars)) for part in text.split("<br>"))


# --- patcher builder ------------------------------------------------------------

class Builder:
    def __init__(self):
        self.boxes = []
        self.lines = []
        self.n = 0

    def _id(self):
        self.n += 1
        return "obj-{}".format(self.n)

    def add(self, raw, rect):
        raw = dict(raw)
        raw["id"] = self._id()
        raw["patching_rect"] = [float(v) for v in rect]
        self.boxes.append({"box": dict(sorted(raw.items()))})
        return raw["id"]

    def comment(self, x, y, w, text, **extra):
        lines = text_lines(text, w)
        raw = {"maxclass": "comment", "numinlets": 1, "numoutlets": 0, "text": text}
        raw.update(extra)
        if lines > 1:
            raw["linecount"] = lines
        h = 20.0 + LINE_H * (lines - 1) if "fontsize" not in extra else 24.0
        return self.add(raw, (x, y, w, h)), h

    def message(self, x, y, text, w=None, **extra):
        w = w or max(30.0, math.ceil(CHAR_W * len(text) + 14))
        raw = {"maxclass": "message", "numinlets": 2, "numoutlets": 1, "outlettype": [""],
               "text": text}
        raw.update(extra)
        return self.add(raw, (x, y, w, 22)), w

    def newobj(self, x, y, text, inlets, outlets, w=None):
        w = w or max(30.0, math.ceil(CHAR_W * len(text) + 14))
        raw = {"maxclass": "newobj", "numinlets": inlets, "numoutlets": outlets, "text": text}
        if outlets:
            raw["outlettype"] = [""] * outlets
        return self.add(raw, (x, y, w, 22)), w

    def button(self, x, y):
        raw = {"maxclass": "button", "numinlets": 1, "numoutlets": 1, "outlettype": ["bang"],
               "parameter_enable": 0}
        return self.add(raw, (x, y, 24, 24))

    def connect(self, src, outlet, dst, inlet=0):
        self.lines.append({"patchline": {"destination": [dst, inlet], "source": [src, outlet]}})


def command_block(b, spec, board, group_key, group, commands, x0, y0, settings):
    """Draw one group at (x0, y0); returns the height."""
    y = y0
    heading = "{} ({})".format(group["en"], len(commands))
    _, h = b.comment(x0, y, 500, heading, fontface=1, fontsize=14.0)
    y += h + 4
    page_url = link(group["page"])
    b.message(x0, y, "; max launchbrowser " + page_url)
    y += 22 + 8
    rows = []
    for command in commands:
        args = spec.args(command, board)
        text = " ".join([command["address"]] + [default_arg(a, board, settings) for a in args])
        width = max(30.0, math.ceil(CHAR_W * len(text) + 14))
        lines = [arg_line(a, board) for a in args] or ["(no arguments)"]
        timing = command.get("timing")
        timings = spec.data["timings"]
        if isinstance(timing, str):
            timing = [timing]
        timing = [t for t in (timing or []) if t in ("stopped", "hiz")]
        if timing:
            lines.append("Accepted: " + " + ".join(timings[t]["en"] for t in timing))
        rows.append((command, text, width, "<br>".join(lines)))
    msg_w = max(w for _, _, w, _ in rows) if rows else 100
    comment_x = x0 + 30 + msg_w + 10
    sender, _ = b.newobj(x0 - 0, 0, "s to" + board, 1, 0)  # moved below
    messages = []
    for command, text, width, comment in rows:
        _, ch = b.comment(comment_x, y, COMMENT_W, comment)
        btn = b.button(x0, y - 1)
        hidden, _ = b.message(comment_x + COMMENT_W + 10, y, "; max launchbrowser " + link(
            group["page"], command["address"]), w=60, hidden=1)
        b.connect(btn, 0, hidden)
        msg, _ = b.message(x0 + 30, y, text, w=width)
        messages.append(msg)
        y += max(24.0, ch) + ROW_GAP
    # move the sender under the block
    for item in b.boxes:
        if item["box"]["id"] == sender:
            item["box"]["patching_rect"] = [x0 + 30.0, y + 6.0, 90.0, 22.0]
    for msg in messages:
        b.connect(msg, 0, sender)
    y += 6 + 22 + 20
    return y - y0, x0 + 30 + msg_w + 10 + COMMENT_W + 10 + 60


def route_groups(spec, board):
    """[(title, [addresses])] of the messages the board sends, by the group of the
    command they answer."""
    group_of = {}
    for command in spec.commands.values():
        if not spec.on_board(command, board):
            continue
        for reply in command.get("response", []):
            reply = reply["message"] if isinstance(reply, dict) else reply
            group_of.setdefault(reply, command["group"])
    result = {}
    for address, message in spec.messages.items():
        if not spec.on_board(message, board):
            continue
        result.setdefault(group_of.get(address), []).append(address)
    ordered = []
    for key, group in spec.data["groups"].items():
        if key in result:
            ordered.append((group["en"], result.pop(key)))
    for key, addresses in result.items():
        ordered.append(("Other messages (reports and errors)", addresses))
    return ordered


def receive_block(b, spec, board, x0, y0):
    y = y0
    _, h = b.comment(x0, y, 500, "Received messages", fontface=1, fontsize=14.0)
    y += h + 6
    receiver, _ = b.newobj(x0, y, "r from" + board, 0, 1)
    y += 22 + 20
    routes = 0
    messages = 0
    for title, addresses in route_groups(spec, board):
        for start in range(0, len(addresses), ROUTE_MAX):
            chunk = addresses[start:start + ROUTE_MAX]
            label = title if len(addresses) <= ROUTE_MAX else "{} ({})".format(
                title, start // ROUTE_MAX + 1)
            _, h = b.comment(x0, y, 500, label, fontface=1)
            y += h + 2
            route, route_w = b.newobj(x0, y, "route " + " ".join(chunk), len(chunk) + 1,
                                      len(chunk) + 1)
            b.connect(receiver, 0, route)
            routes += 1
            y += 22 + 24
            for i, address in enumerate(chunk):
                args = spec.args(spec.messages[address], board)
                names = " ".join("({}){}".format(a.get("type") or "int", a["name"]) for a in args)
                _, h = b.comment(x0, y, 520, (address + " " + names).strip())
                y += h
                text = "set " + " ".join("$%d" % n for n in range(1, max(1, len(args)) + 1))
                msg, _ = b.message(x0, y, text, w=330)
                b.connect(route, i, msg)
                messages += 1
                y += 22 + 8
            y += 14
    return y - y0, routes, messages


def build(board, spec):
    settings = {s["key"]: s for s in spec.data["settings"]}
    b = Builder()
    groups = spec.data["groups"]
    blocks = []
    for key, group in groups.items():
        commands = [c for c in spec.data["commands"]
                    if c["group"] == key and spec.on_board(c, board)]
        if commands:
            blocks.append((key, group, commands))
    # estimated height of each block to split the groups into columns in order
    def estimate(commands):
        total = 80
        for c in commands:
            t = c.get("timing")
            t = [t] if isinstance(t, str) else (t or [])
            lines = max(1, len(spec.args(c, board))) + (1 if any(x in ("stopped", "hiz") for x in t) else 0)
            total += max(24.0, 20.0 + LINE_H * (lines - 1)) + ROW_GAP
        return total + 60
    heights = [estimate(c) for _, _, c in blocks]
    target = sum(heights) / COLUMNS
    columns, current, acc = [], [], 0.0
    for block, h in zip(blocks, heights):
        if current and acc + h / 2 > target and len(columns) < COLUMNS - 1:
            columns.append(current)
            current, acc = [], 0.0
        current.append(block)
        acc += h
    columns.append(current)

    b.comment(20, 10, 900, "Reference: every {} command. Click a message box to send it (the arguments "
              "are default values). The round button opens the reference page of the command."
              .format(board), fontsize=14.0, fontface=1)
    x = 20.0
    max_y = 0.0
    counts = {}
    for column in columns:
        y = 60.0
        col_w = 0.0
        for key, group, commands in column:
            h, w = command_block(b, spec, board, key, group, commands, x, y, settings)
            counts[group["en"]] = len(commands)
            y += h
            col_w = max(col_w, w - x)
        max_y = max(max_y, y)
        x += col_w + BLOCK_GAP
    rh, routes, received = receive_block(b, spec, board, x, 60.0)
    max_y = max(max_y, 60.0 + rh)
    width = x + 560
    data = {"patcher": {
        "fileversion": 1, "appversion": dict(APPVERSION), "classnamespace": "box",
        "rect": [60.0, 100.0, min(1500.0, width), 900.0],
        "boxes": b.boxes, "lines": b.lines, "autosave": 0}}
    stats = {"boxes": len(b.boxes), "lines": len(b.lines), "per_group": counts,
             "routes": routes, "received_messages": received,
             "size": [round(width), round(max_y)]}
    return data, stats


def check(data):
    """Raise when ids repeat or a patchline points at a missing box or outlet/inlet."""
    boxes = {}
    for item in data["patcher"]["boxes"]:
        box = item["box"]
        if box["id"] in boxes:
            raise ValueError("duplicate id " + box["id"])
        boxes[box["id"]] = box
    for item in data["patcher"]["lines"]:
        line = item["patchline"]
        for key, count in (("source", "numoutlets"), ("destination", "numinlets")):
            ident, index = line[key]
            if ident not in boxes:
                raise ValueError("line to missing box " + ident)
            if not 0 <= index < boxes[ident][count]:
                raise ValueError("line {} {} outside {} of {}".format(key, index, count, ident))
    maxpat.Patch(data)  # the reader of dev/ accepts it too


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--board", default="both", choices=["STEP400", "STEP800", "both"])
    parser.add_argument("--yaml", default=str(DEFAULT_YAML))
    parser.add_argument("--out", default=str(REPO / "dev" / "out"))
    options = parser.parse_args()
    spec = Spec(options.yaml)
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    for board in (["STEP400", "STEP800"] if options.board == "both" else [options.board]):
        data, stats = build(board, spec)
        check(data)
        path = out / "Reference_{}.maxpat".format(board)
        maxpat.write(path, data)
        size = path.stat().st_size
        print("{}: {} boxes, {} lines, {} routes, {} received messages, {} bytes, patch area {}x{}".format(
            board, stats["boxes"], stats["lines"], stats["routes"], stats["received_messages"],
            size, *stats["size"]))
        print("  commands per group:", stats["per_group"])


if __name__ == "__main__":
    main()
