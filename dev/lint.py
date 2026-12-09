"""Check a sample patch against spec/osc-commands.yaml. Never writes the patch.

    python dev/lint.py --board STEP400 STEP400.maxpat
"""
import argparse
import json
import re
from pathlib import Path

import yaml

import maxpat
from spec import DEFAULT_YAML, REPO, Spec, allowed, describe_allowed

TEMPLATE_OBJECTS = ("pack", "pak", "prepend", "sprintf", "loadmess", "t", "trigger", "append")
ROUTE_OBJECTS = ("route", "routepass", "OSC-route")
VALUE_UI = ("number", "flonum", "live.numbox", "live.dial", "live.slider", "dial",
            "slider", "multislider", "incdec", "umenu", "toggle")
NUMBER_RE = re.compile(r"^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")


def number(atom):
    if not NUMBER_RE.match(atom):
        return None
    return float(atom) if any(c in atom for c in ".eE") else int(atom)


# --- sent messages -----------------------------------------------------------

def collect_sends(patch):
    sends, unclassified = [], []
    for box in patch.boxes():
        if box.maxclass == "message":
            for receiver, atoms in maxpat.split_messages(box.text):
                if maxpat.is_address(atoms[0]):
                    sends.append({"box": box, "kind": "message", "receiver": receiver,
                                  "address": atoms[0], "args": atoms[1:]})
        elif box.name and box.name not in ROUTE_OBJECTS:
            hits = [i for i, a in enumerate(box.args) if maxpat.is_address(a)]
            if not hits:
                continue
            if box.name in TEMPLATE_OBJECTS and hits[0] == 0:
                sends.append({"box": box, "kind": box.name, "receiver": None,
                              "address": box.args[0], "args": box.args[1:]})
            else:
                unclassified.append(box.describe())
    for send in sends:
        send["reaches_udpsend"] = patch.reaches(send["box"], "udpsend")
    return sends, unclassified


def check_literal(atom, arg, board):
    """Findings [(level, kind, text)] for one atom against one argument."""
    if atom.startswith("$") or atom.startswith("%"):
        return []
    kind = arg.get("type")
    if kind == "string":
        return []
    value = number(atom)
    name = arg["name"]
    if value is None:
        return [("error", "type", "{} は {} だが `{}`".format(name, kind, atom))]
    findings = []
    if kind in ("int", "bool") and isinstance(value, float):
        findings.append(("note", "type", "{} は {} だが小数の字句 `{}`".format(name, kind, atom)))
    if kind == "float" and isinstance(value, int):
        findings.append(("note", "type", "{} は float だが整数の字句 `{}`".format(name, atom)))
    low, high, extra = allowed(arg, board)
    if low is not None and not (low <= value <= high) and value not in extra:
        findings.append(("error", "range", "{} = {} は範囲外（{}）".format(
            name, atom, describe_allowed(arg, board))))
    return findings


def check_send(send, spec, board):
    address = send["address"]
    command = spec.commands.get(address)
    if command is None:
        return [("error", "address", "`{}` は commands にない".format(address))]
    findings = []
    if not spec.on_board(command, board):
        findings.append(("error", "board", "`{}` は {} にないコマンド（{} のみ）".format(
            address, board, ", ".join(command.get("boards", [])))))
        return findings
    if send["kind"] == "prepend":
        return findings  # the remaining arguments come from the input
    args = spec.args(command, board)
    given = send["args"]
    if send["kind"] in ("message", "pack", "pak", "sprintf") and len(given) != len(args):
        findings.append(("error", "count", "引数が {} 個（必要は {} 個: {}）".format(
            len(given), len(args), ", ".join(a["name"] for a in args) or "なし")))
    for atom, arg in zip(given, args):
        findings.extend(check_literal(atom, arg, board))
    return findings


# --- value sources -> message arguments --------------------------------------

class Trace:
    def __init__(self, patch):
        self.patch = patch

    def run(self, box, outlet):
        self.sinks, self.stops, self.seen = [], [], set()
        self._follow(box, outlet)
        return self.sinks, self.stops

    def _stop(self, box, why):
        entry = {"at": box.describe(), "why": why}
        if entry not in self.stops:
            self.stops.append(entry)

    def _sink(self, box, address, index):
        entry = {"box": box, "address": address, "index": index}
        if entry not in self.sinks:
            self.sinks.append(entry)

    def _follow(self, box, outlet):
        for dst, inlet in self.patch.successors(box, outlet):
            key = (dst.path, dst.id, inlet)
            if key not in self.seen:
                self.seen.add(key)
                self._visit(dst, inlet)

    def _visit(self, box, inlet):
        name = box.name
        if box.maxclass == "message":
            self._message(box, inlet)
        elif name in ("pack", "pak"):
            if box.args and maxpat.is_address(box.args[0]):
                if inlet >= 1:
                    self._sink(box, box.args[0], inlet - 1)
                else:
                    self._stop(box, "pack/pak の左端（アドレスの位置）に入る")
            else:
                self._unaddressed_pack(box, inlet)
        elif name == "prepend":
            if box.args and maxpat.is_address(box.args[0]):
                self._sink(box, box.args[0], len(box.args) - 1)
            else:
                self._stop(box, "アドレスでない prepend")
        elif name in ("t", "trigger"):
            for k, kind in enumerate(box.args or ["i", "i"]):
                if kind in ("i", "f", "l", "s", "a"):
                    self._follow(box, k)
        elif name in ("i", "int", "f", "float"):
            self._follow(box, 0)
        elif name in ("s", "send", "r", "receive") or box.maxclass in ("inlet", "outlet"):
            self._follow(box, 0 if name in ("r", "receive") or box.maxclass == "inlet" else None)
        elif box.maxclass in VALUE_UI:
            self._stop(box, "別の UI（{}）に入る。その先はその UI の行で見る".format(box.maxclass))
        elif box.maxclass in ("comment",):
            pass
        else:
            self._stop(box, "`{}` は値を変えうる／追う対象外".format(name or box.maxclass))

    def _unaddressed_pack(self, box, inlet):
        targets = list(self.patch.successors(box, 0))
        for dst, _ in targets:
            if dst.name == "prepend" and dst.args and maxpat.is_address(dst.args[0]):
                self._sink(dst, dst.args[0], len(dst.args) - 1 + inlet)
            else:
                self._stop(box, "アドレスのない pack/pak")

    def _message(self, box, inlet):
        if inlet != 0:
            self._stop(box, "message の右インレット（中身の書き換え）")
            return
        for receiver, atoms in maxpat.split_messages(box.text):
            if maxpat.is_address(atoms[0]):
                for index, atom in enumerate(atoms[1:]):
                    if atom == "$1":
                        self._sink(box, atoms[0], index)
            elif atoms == ["$1"] and receiver is None:
                self._follow(box, 0)
            elif any("$" in a for a in atoms):
                self._stop(box, "アドレスのない message `{}`".format(box.text))


def menu_items(box):
    items, current = [], []
    for atom in box.raw.get("items", []):
        if atom == ",":
            items.append(current)
            current = []
        else:
            current.append(atom)
    if current:
        items.append(current)
    return [" ".join(str(a) for a in item) for item in items]


def limits(box):
    if box.maxclass.startswith("live."):
        values = box.raw.get("saved_attribute_attributes", {}).get("valueof", {})
        return values.get("parameter_mmin", 0.0), values.get("parameter_mmax", 127.0)
    if box.maxclass == "multislider":
        pair = box.raw.get("setminmax", [-1.0, 1.0])
        return pair[0], pair[1]
    return box.raw.get("minimum"), box.raw.get("maximum")


def constant_values(box):
    if box.maxclass != "message":
        return None
    messages = maxpat.split_messages(box.text)
    if len(messages) != 1 or messages[0][0] is not None:
        return None
    values = [number(a) for a in messages[0][1]]
    if len(values) != 1 or values[0] is None:
        return None
    return values


def compare(box, arg, board):
    """(verdict, text) for one UI box feeding one argument."""
    low, high, extra = allowed(arg, board)
    is_id = bool(extra)
    constants = constant_values(box)
    if box.maxclass == "toggle":
        constants = [0, 1]
    if box.maxclass == "umenu":
        items = menu_items(box)
        numbers = [number(i) for i in items]
        if any(n is None for n in numbers):
            # label menu: the left outlet gives the index
            numbers = list(range(len(items)))
        if low is None:
            return "unknown", "範囲の指定なし"
        bad = [n for n in numbers if not (low <= n <= high) and n not in extra]
        if bad:
            return "wide", "範囲外の項目 {}".format(bad)
        if arg.get("type") in ("int", "bool") and high - low < 64:
            missing = [n for n in list(range(int(low), int(high) + 1)) + extra if n not in numbers]
            if missing:
                return "narrow", "選べない値 {}".format(missing)
        return "ok", ""
    if constants is not None:
        if low is None:
            return "unknown", "範囲の指定なし"
        bad = [v for v in constants if not (low <= v <= high) and v not in extra]
        return ("wide", "範囲外の値 {}".format(bad)) if bad else ("ok", "")
    minimum, maximum = limits(box)
    shown = "min={} max={}".format(minimum, maximum)
    if low is None:
        return "unknown", "範囲の指定なし（{}）".format(shown)
    upper = max([high] + extra)
    problems = []
    if minimum is None or maximum is None:
        problems.append("missing")
    if (minimum is not None and minimum < low) or (maximum is not None and maximum > upper):
        problems.append("wide")
    if (minimum is not None and minimum > low) or (maximum is not None and maximum < high):
        problems.append("narrow")
    if not problems:
        if is_id:
            return "id", "{}（min/max では {} 〜 {} の間の無効な値を防げない）".format(
                shown, high + 1, upper - 1)
        return "ok", ""
    return "+".join(problems), shown


def check_values(patch, sends, spec, board):
    rows, untraced = [], []
    tracer = Trace(patch)
    for box in patch.boxes():
        constant = constant_values(box) is not None
        if box.maxclass not in VALUE_UI and not constant:
            continue
        # umenu: right outlet gives the item text, left one the index
        outlets = [0]
        if box.maxclass == "umenu" and all(number(i) is not None for i in menu_items(box)):
            outlets = [1]
        sinks, stops = [], []
        for outlet in outlets:
            more_sinks, more_stops = tracer.run(box, outlet)
            sinks += more_sinks
            stops += more_stops
        for stop in stops:
            untraced.append({"source": box.describe(), "maxclass": box.maxclass,
                             "constant": constant, "at": stop["at"], "why": stop["why"]})
        for sink in sinks:
            command = spec.commands.get(sink["address"])
            if command is None or not spec.on_board(command, board):
                continue  # reported by the message checks
            args = spec.args(command, board)
            row = {"source": box.describe(), "path": box.path, "id": box.id,
                   "maxclass": "message(定数)" if constant else box.maxclass,
                   "into": sink["box"].describe(), "address": sink["address"]}
            if sink["index"] >= len(args):
                row.update(arg="#{}".format(sink["index"] + 1), allowed="-",
                           verdict="extra", detail="引数の数を超える位置に入る")
            else:
                arg = args[sink["index"]]
                verdict, detail = compare(box, arg, board)
                row.update(arg=arg["name"], allowed=describe_allowed(arg, board),
                           verdict=verdict, detail=detail)
            rows.append(row)
    return rows, untraced


# --- received messages -------------------------------------------------------

def unpacks_after(patch, box, outlet, depth=0):
    for dst, inlet in patch.successors(box, outlet):
        if dst.name == "unpack" and inlet == 0:
            yield dst
        elif dst.name in ("t", "trigger") and depth < 4:
            for k in range(len(dst.args) or 2):
                yield from unpacks_after(patch, dst, k, depth + 1)


def check_receives(patch, spec, board):
    routes, handled, unpack_rows = [], {}, []
    for box in patch.boxes():
        if box.name not in ROUTE_OBJECTS:
            continue
        for outlet, selector in enumerate(box.args):
            if not maxpat.is_address(selector):
                continue
            message = spec.messages.get(selector)
            problem = ""
            if message is None:
                problem = "messages にない"
            elif not spec.on_board(message, board):
                problem = "{} は送らない（{} のみ）".format(board, ", ".join(message["boards"]))
            connected = bool(list(patch.successors(box, outlet)))
            routes.append({"at": box.describe(), "address": selector,
                           "connected": connected, "problem": problem})
            if message is None or problem:
                continue
            handled.setdefault(selector, []).append(box.describe())
            args = spec.args(message, board)
            for unpack in unpacks_after(patch, box, outlet):
                types = unpack.args or ["0", "0"]
                row = {"address": selector, "unpack": unpack.describe(),
                       "outlets": len(types), "args": len(args),
                       "arg_names": [a["name"] for a in args], "notes": []}
                if len(types) > len(args):
                    row["notes"].append("outlet が引数より多い（余りは何も出ない）")
                    for extra in range(len(args), len(types)):
                        for dst, _ in patch.successors(unpack, extra):
                            row["notes"].append("outlet {} の先: {}".format(extra, dst.describe()))
                elif len(types) < len(args):
                    row["notes"].append("outlet が引数より少ない（{} を捨てる）".format(
                        ", ".join(row["arg_names"][len(types):])))
                for atom, arg in zip(types, args):
                    kind = arg.get("type")
                    value = number(atom)
                    if kind == "float" and isinstance(value, int):
                        row["notes"].append("{} は float だが整数で受ける（切り捨て）".format(arg["name"]))
                    if kind == "string" and value is not None:
                        row["notes"].append("{} は string だが数値で受ける".format(arg["name"]))
                unpack_rows.append(row)
    unhandled = [a for a, m in spec.messages.items()
                 if spec.on_board(m, board) and a not in handled]
    return routes, handled, unhandled, unpack_rows


# --- colours, versions, coverage ---------------------------------------------

BACKGROUND_KEYS = ("bgcolor", "bgcolor2", "bgfillcolor", "bgfillcolor_color",
                   "bgfillcolor_color1", "bgoncolor", "activebgcolor", "activebgoncolor")
TEXT_KEYS = ("textcolor", "textoncolor", "activetextcolor", "activetextoncolor",
             "textjustification_color")
PATCHER_KEYS = ("bgcolor", "editing_bgcolor", "locked_bgcolor", "bgfillcolor",
                "textcolor", "default_bgcolor", "default_textcolor")


def check_colors(patch):
    one_sided, both, other_keys = [], [], {}
    for box in patch.boxes():
        keys = [k for k in box.raw if "color" in k.lower()]
        background = [k for k in keys if k in BACKGROUND_KEYS]
        text = [k for k in keys if k in TEXT_KEYS]
        for key in keys:
            if key not in BACKGROUND_KEYS + TEXT_KEYS:
                other_keys[key] = other_keys.get(key, 0) + 1
        if not background and not text:
            continue
        row = {"path": box.path, "id": box.id, "maxclass": box.maxclass,
               "text": " ".join(box.text.split())[:80], "background": background,
               "text_keys": text, "values": {k: box.raw[k] for k in background + text}}
        (both if background and text else one_sided).append(row)
    patchers = {path: {k: p.raw[k] for k in p.raw if k in PATCHER_KEYS or "color" in k}
                for path, p in patch.patchers.items()}
    return {"one_sided": one_sided, "both": both, "other_color_keys": other_keys,
            "patcher_colors": {k: v for k, v in patchers.items() if v}}


def inventory(patch):
    classes, objects = {}, {}
    for box in patch.boxes():
        classes[box.maxclass] = classes.get(box.maxclass, 0) + 1
        if box.name:
            objects[box.name] = objects.get(box.name, 0) + 1
    versions = {}
    for path, patcher in patch.patchers.items():
        v = patcher.raw.get("appversion", {})
        key = "{}.{}.{}".format(v.get("major"), v.get("minor"), v.get("revision"))
        versions[key] = versions.get(key, 0) + 1
    return {"appversion": patch.appversion, "patcher_appversions": versions,
            "maxclasses": classes, "objects": objects}


def coverage(spec, board, sends):
    sent = {s["address"] for s in sends if s["reaches_udpsend"]}
    groups = {}
    for address, command in spec.commands.items():
        if spec.on_board(command, board):
            group = groups.setdefault(command["group"], {"sent": [], "not_sent": []})
            group["sent" if address in sent else "not_sent"].append(address)
    return groups


# --- run and report ------------------------------------------------------------

def lint(patch, spec, board, allow):
    sends, unclassified = collect_sends(patch)
    findings, intentional, not_sent_boxes = [], [], []
    used_allow = set()
    for send in sends:
        box = send["box"]
        row = {"path": box.path, "id": box.id, "text": " ".join(box.text.split()),
               "address": send["address"]}
        if not send["reaches_udpsend"]:
            # display boxes and dead boxes: listed, not checked as commands
            fed = sorted({i for _, _, i in box.patcher.incoming(box.id)})
            not_sent_boxes.append(dict(row, fed_inlets=fed))
            continue
        entry = next((n for n, a in enumerate(allow)
                      if a["path"] == box.path and a["text"] == box.text), None)
        result = check_send(send, spec, board)
        if entry is not None:
            used_allow.add(entry)
            intentional.append(dict(row, reason=allow[entry]["reason"],
                                    findings=[f[2] for f in result]))
            continue
        for level, kind, text in result:
            findings.append(dict(row, level=level, kind=kind, detail=text))
    values, untraced = check_values(patch, sends, spec, board)
    routes, handled, unhandled, unpack_rows = check_receives(patch, spec, board)
    return {
        "file": patch.filename, "board": board, "firmware": spec.firmware,
        "send_count": len(sends),
        "findings": findings, "intentional": intentional,
        "unused_allow": [a for n, a in enumerate(allow) if n not in used_allow],
        "not_reaching_udpsend": not_sent_boxes,
        "unclassified_objects": unclassified,
        "values": values, "untraced": untraced,
        "routes": routes, "handled": handled, "unhandled_messages": unhandled,
        "unpack": unpack_rows,
        "coverage": coverage(spec, board, sends),
        "colors": check_colors(patch),
        "inventory": inventory(patch),
    }


def table(header, rows):
    if not rows:
        return "なし\n"
    def cell(value):
        return str(value).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def markdown(r):
    out = ["# lint: {} ({}, firmware {})\n".format(r["file"], r["board"], r["firmware"])]
    add = out.append
    add("## 送るメッセージ（{} 件を取り出した）\n".format(r["send_count"]))
    for level, title in (("error", "誤り"), ("note", "注意（字句の型）")):
        rows = [f for f in r["findings"] if f["level"] == level]
        add("### {}（{}）\n".format(title, len(rows)))
        add(table(["パス", "id", "box", "種類", "内容"],
                  [[f["path"], f["id"], "`%s`" % f["text"], f["kind"], f["detail"]] for f in rows]))
    add("### わざと（lint_allow.yaml）\n")
    add(table(["パス", "box", "理由", "検査の指摘"],
              [[f["path"], "`%s`" % f["text"], f["reason"], "; ".join(f["findings"])]
               for f in r["intentional"]]))
    if r["unused_allow"]:
        add("許可の一覧で一致しなかったもの: {}\n".format(r["unused_allow"]))
    add("### udpsend に届かない box（表示用・未接続。引数は検査していない）\n")
    add(table(["パス", "id", "box", "入力のあるインレット"],
              [[f["path"], f["id"], "`%s`" % f["text"], f["fed_inlets"]]
               for f in r["not_reaching_udpsend"]]))
    if r["unclassified_objects"]:
        add("分類できないアドレスつきオブジェクト: {}\n".format(r["unclassified_objects"]))

    add("## UI・定数 → 引数の範囲\n")
    counts = {}
    for row in r["values"]:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    add("判定の数: {}\n".format(counts))
    add("missing=min/max がない、wide=広すぎる、narrow=狭すぎる、id=motorID の数値ボックス、"
        "unknown=YAML に範囲がない\n")
    header = ["元", "種類", "アドレス", "引数", "YAML", "判定", "内容"]
    def cells(row):
        return [row["source"], row["maxclass"], row["address"], row["arg"],
                row["allowed"], row["verdict"], row["detail"]]
    add("### 範囲が合わないもの\n")
    add(table(header, [cells(x) for x in r["values"] if x["verdict"] not in ("ok", "id", "unknown")]))
    add("### motorID の数値ボックス\n")
    add(table(header, [cells(x) for x in r["values"] if x["verdict"] == "id"]))
    add("### YAML に範囲がない\n")
    add(table(header, [cells(x) for x in r["values"] if x["verdict"] == "unknown"]))
    add("### 追えなかったもの（{}）\n".format(len(r["untraced"])))
    add(table(["元", "止まった所", "理由"],
              [[x["source"], x["at"], x["why"]] for x in r["untraced"]]))

    add("## 受けるメッセージ\n")
    add("### route の引数の問題\n")
    add(table(["route", "アドレス", "内容"],
              [[x["at"], x["address"], x["problem"]] for x in r["routes"] if x["problem"]]))
    add("### route の outlet が未接続\n")
    add(table(["route", "アドレス"],
              [[x["at"], x["address"]] for x in r["routes"] if not x["connected"]]))
    add("### どこでも受けていないメッセージ（{}）\n".format(len(r["unhandled_messages"])))
    add(", ".join("`%s`" % a for a in r["unhandled_messages"]) + "\n")
    add("### unpack の数・型\n")
    add(table(["アドレス", "unpack", "outlet", "引数", "内容"],
              [[x["address"], x["unpack"], x["outlets"], x["args"], "; ".join(x["notes"])]
               for x in r["unpack"] if x["notes"]]))

    add("## 網羅（group ごと）\n")
    sent = sum(len(g["sent"]) for g in r["coverage"].values())
    total = sent + sum(len(g["not_sent"]) for g in r["coverage"].values())
    add("{} / {} コマンドを送っている\n".format(sent, total))
    add(table(["group", "送る", "全", "送っていない"],
              [[name, len(g["sent"]), len(g["sent"]) + len(g["not_sent"]),
                " ".join(g["not_sent"])] for name, g in r["coverage"].items()]))

    colors = r["colors"]
    add("## 色\n")
    add("片方だけ指定: {}、両方指定: {}、そのほかの色の属性: {}\n".format(
        len(colors["one_sided"]), len(colors["both"]), colors["other_color_keys"] or "なし"))
    add("パッチャーの背景などの色: {}\n".format(colors["patcher_colors"] or "どのパッチャーも持たない"))
    add(table(["パス", "id", "maxclass", "指定", "値", "本文"],
              [[x["path"], x["id"], x["maxclass"], ",".join(x["background"] + x["text_keys"]),
                x["values"], x["text"]] for x in colors["one_sided"]]))

    inv = r["inventory"]
    add("## Max の版とオブジェクト\n")
    add("appversion: {}（パッチャーごと: {}）\n".format(inv["appversion"], inv["patcher_appversions"]))
    add("maxclass: " + ", ".join("{}×{}".format(k, v) for k, v in sorted(inv["maxclasses"].items())) + "\n")
    add("オブジェクト: " + ", ".join("`{}`×{}".format(k, v) for k, v in sorted(inv["objects"].items())) + "\n")
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("patch")
    parser.add_argument("--board", required=True, choices=["STEP400", "STEP800"])
    parser.add_argument("--yaml", default=str(DEFAULT_YAML))
    parser.add_argument("--allow", default=str(Path(__file__).with_name("lint_allow.yaml")))
    parser.add_argument("--out", default=str(REPO / "claude_docs" / "e1a"))
    options = parser.parse_args()

    allow = yaml.safe_load(Path(options.allow).read_text(encoding="utf-8")) or []
    result = lint(maxpat.load(options.patch), Spec(options.yaml), options.board, allow)
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = "lint_" + Path(options.patch).stem
    (out / (stem + ".json")).write_text(
        json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / (stem + ".md")).write_text(markdown(result), encoding="utf-8")
    print("{}: errors {}, notes {}, range rows not ok {}, untraced {}".format(
        stem, sum(f["level"] == "error" for f in result["findings"]),
        sum(f["level"] == "note" for f in result["findings"]),
        sum(v["verdict"] not in ("ok", "id", "unknown") for v in result["values"]),
        len(result["untraced"])))


if __name__ == "__main__":
    main()
