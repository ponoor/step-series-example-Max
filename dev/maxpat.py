"""Read-only access to Max patcher files (.maxpat).

Shared by lint.py, comments.py and diff_boards.py (and, later, by the generator).

Command line: ``python dev/maxpat.py roundtrip FILE...`` loads each file, dumps it
into a temporary directory and reports what differs. The input is never written.
"""
import json
import sys
import tempfile
from pathlib import Path


class Box:
    def __init__(self, patcher, raw):
        self.patcher = patcher
        self.raw = raw
        self.id = raw["id"]
        self.maxclass = raw["maxclass"]
        self.text = raw.get("text", "")
        self.rect = raw.get("patching_rect", [0, 0, 0, 0])
        self.sub = None  # Patcher, when the box holds one

    @property
    def path(self):
        return self.patcher.path

    def set(self, key, value):
        """Set an attribute. Max writes the attributes of a box in sorted order, so
        the dictionary is kept sorted."""
        self.raw[key] = value
        items = sorted(self.raw.items())
        self.raw.clear()
        self.raw.update(items)

    @property
    def words(self):
        return self.text.split()

    @property
    def name(self):
        """Object name of a newobj box, '' otherwise."""
        if self.maxclass != "newobj" or not self.words:
            return ""
        return self.words[0]

    @property
    def args(self):
        return self.words[1:] if self.name else []

    def describe(self):
        label = self.text if self.text else self.maxclass
        label = " ".join(label.split())
        if len(label) > 60:
            label = label[:57] + "..."
        return "{} [{} {}]".format(self.path, self.id, label)


class Patcher:
    def __init__(self, path, raw, parent_box=None):
        self.path = path
        self.raw = raw
        self.parent_box = parent_box
        self.boxes = {}
        self.lines = []  # (src_id, outlet, dst_id, inlet, raw)
        self._out = {}
        self._in = {}

    def outgoing(self, box_id, outlet=None):
        """[(outlet, destination Box, inlet)] of one box."""
        return [(o, self.boxes[d], i) for o, d, i in self._out.get(box_id, [])
                if outlet is None or o == outlet]

    def incoming(self, box_id):
        """[(source Box, outlet, inlet)] of one box."""
        return [(self.boxes[s], o, i) for s, o, i in self._in.get(box_id, [])]


class Patch:
    def __init__(self, data, filename=""):
        self.data = data
        self.filename = filename
        self.patchers = {}  # path -> Patcher, in document order
        self.root = self._walk(data["patcher"], "/", None)

    def _walk(self, raw, path, parent_box):
        patcher = Patcher(path, raw, parent_box)
        self.patchers[path] = patcher
        for item in raw.get("boxes", []):
            box = Box(patcher, item["box"])
            if box.id in patcher.boxes:
                raise ValueError("duplicate box id {} in {}".format(box.id, path))
            patcher.boxes[box.id] = box
        for item in raw.get("lines", []):
            line = item["patchline"]
            s, o = line["source"]
            d, i = line["destination"]
            patcher.lines.append((s, o, d, i, line))
            patcher._out.setdefault(s, []).append((o, d, i))
            patcher._in.setdefault(d, []).append((s, o, i))
        for box in patcher.boxes.values():
            if "patcher" in box.raw:
                label = box.text or box.maxclass
                sub_path = path.rstrip("/") + "/" + label
                n = 2
                while sub_path in self.patchers:
                    sub_path = "{}/{}#{}".format(path.rstrip("/"), label, n)
                    n += 1
                box.sub = self._walk(box.raw["patcher"], sub_path, box)
        return patcher

    @property
    def appversion(self):
        v = self.data["patcher"].get("appversion", {})
        return "{}.{}.{}".format(v.get("major"), v.get("minor"), v.get("revision"))

    def boxes(self):
        for patcher in self.patchers.values():
            for box in patcher.boxes.values():
                yield box

    def receivers(self, name):
        return [b for b in self.boxes()
                if b.name in ("r", "receive") and b.args[:1] == [name]]

    def successors(self, box, outlet=None):
        """Every (Box, inlet) fed by ``box``, crossing s/r pairs and subpatchers."""
        if box.name in ("s", "send") and box.args:
            for r in self.receivers(box.args[0]):
                yield from self.successors(r)
            return
        if box.maxclass == "outlet" and box.patcher.parent_box is not None:
            parent = box.patcher.parent_box
            yield from self.successors(parent, box.raw.get("index", 1) - 1)
            return
        for _, dst, inlet in box.patcher.outgoing(box.id, outlet):
            if dst.sub is not None:
                for inner in dst.sub.boxes.values():
                    if inner.maxclass == "inlet" and inner.raw.get("index", 1) - 1 == inlet:
                        yield inner, 0
            else:
                yield dst, inlet

    def reaches(self, box, target_name):
        """True when the output of ``box`` can arrive at an object named so."""
        seen = set()
        stack = [box]
        while stack:
            current = stack.pop()
            for dst, _ in self.successors(current):
                key = (dst.path, dst.id)
                if key in seen:
                    continue
                seen.add(key)
                if dst.name == target_name:
                    return True
                stack.append(dst)
        return False


def load_text(text, filename=""):
    return Patch(json.loads(text), filename)


def load(path):
    path = Path(path)
    return load_text(path.read_text(encoding="utf-8"), path.name)


def split_messages(text):
    """Split the text of a message box into [(receiver or None, [atoms])].

    ',' separates messages; ';' starts a line whose first word is a receiver.
    """
    messages = []
    atoms = []
    atom = ""
    has_atom = False
    send_mode = False
    quoted = False

    def end_atom():
        nonlocal atom, has_atom
        if has_atom:
            atoms.append(atom)
        atom, has_atom = "", False

    def end_message():
        nonlocal atoms
        end_atom()
        if atoms:
            if send_mode:
                messages.append((atoms[0], atoms[1:]))
            else:
                messages.append((None, atoms))
        atoms = []

    i = 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            atom += text[i + 1]
            has_atom = True
            i += 2
            continue
        if c == '"':
            quoted = not quoted
            has_atom = True
        elif quoted:
            atom += c
        elif c.isspace():
            end_atom()
        elif c == ",":
            end_message()
        elif c == ";":
            end_message()
            send_mode = True
        else:
            atom += c
            has_atom = True
        i += 1
    end_message()
    return messages


def is_address(atom):
    return len(atom) > 1 and atom.startswith("/") and atom[1].isalpha()


# --- Writing, in the way Max 9 saves a patcher --------------------------------

def _scalar(value):
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def _dump(value, level, out):
    pad = "    " * (level + 1)
    if isinstance(value, dict):
        if not value:
            out.append("{  }")
            return
        out.append("{\n")
        items = list(value.items())
        for n, (key, item) in enumerate(items):
            out.append(pad + json.dumps(key, ensure_ascii=False) + ": ")
            _dump(item, level + 1, out)
            out.append(",\n" if n < len(items) - 1 else "\n")
        out.append("    " * level + "}")
    elif isinstance(value, list):
        if not value:
            out.append("[  ]")
        elif all(not isinstance(v, (dict, list)) for v in value):
            out.append("[ " + ", ".join(_scalar(v) for v in value) + " ]")
        else:
            out.append("[\n")
            for n, item in enumerate(value):
                out.append(pad)
                _dump(item, level + 1, out)
                out.append(",\n" if n < len(value) - 1 else "\n")
            out.append("    " * level + "]")
    else:
        out.append(_scalar(value))


def dumps(data):
    """Text of a patcher in the way Max 9 writes it (4 spaces, arrays of plain
    values on one line, LF, no newline at the end)."""
    out = []
    _dump(data, 0, out)
    return "".join(out)


def write(path, data):
    """Write ``data`` (a dict, or a Patch) to ``path`` as UTF-8 with LF."""
    if isinstance(data, Patch):
        data = data.data
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(dumps(data))


# --- JSON round trip ---------------------------------------------------------

def _strict(text):
    """Parse keeping key order, duplicate keys and number spellings."""
    return json.loads(text, object_pairs_hook=lambda p: ("obj", p),
                      parse_float=lambda s: ("float", s),
                      parse_int=lambda s: ("int", s))


def _duplicates(node, found):
    if isinstance(node, tuple) and node[0] == "obj":
        keys = [k for k, _ in node[1]]
        found.extend(k for k in set(keys) if keys.count(k) > 1)
        for _, v in node[1]:
            _duplicates(v, found)
    elif isinstance(node, list):
        for v in node:
            _duplicates(v, found)
    return found


def roundtrip(path):
    original = Path(path).read_bytes()
    text = original.decode("utf-8")
    dumped = json.dumps(json.loads(text), indent="\t", ensure_ascii=False,
                        separators=(",", " : "))
    if text.endswith("\n"):
        dumped += "\n"
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / Path(path).name
        out.write_bytes(dumped.encode("utf-8"))
        again = out.read_bytes().decode("utf-8")
    a, b = _strict(text), _strict(again)

    values_equal = json.loads(text) == json.loads(again)
    return {
        "file": Path(path).name,
        "same_bytes": again.encode("utf-8") == original,
        "same_keys_order_values": a[0] == "obj" and values_equal
        and json.dumps(json.loads(text)) == json.dumps(json.loads(again)),
        "same_number_spelling": a == b,
        "duplicate_keys": _duplicates(a, []),
        "original_lines": text.count("\n"),
        "dumped_lines": again.count("\n"),
        "same_ignoring_whitespace": "".join(text.split()) == "".join(again.split()),
        "ends_with_newline": text.endswith("\n"),
        "has_crlf": b"\r\n" in original,
        "empty_array_as_written_by_max": "[  ]" in text,
        "empty_object_as_written_by_max": "{  }" in text,
    }


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "roundtrip":
        sys.exit("usage: python dev/maxpat.py roundtrip FILE...")
    for name in sys.argv[2:]:
        print(json.dumps(roundtrip(name), indent=2, ensure_ascii=False))
