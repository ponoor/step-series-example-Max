"""Read spec/osc-commands.yaml (read only) and answer per-board questions."""
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
DEFAULT_YAML = REPO.parent / "step-series-support" / "spec" / "osc-commands.yaml"


class Spec:
    def __init__(self, path=DEFAULT_YAML):
        self.path = Path(path)
        self.data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        self.firmware = self.data["firmware"]
        self.commands = {c["address"]: c for c in self.data["commands"]}
        self.messages = {m["address"]: m for m in self.data["messages"]}

    def motors(self, board):
        return self.data["boards"][board]["motors"]

    def on_board(self, entry, board):
        return board in entry.get("boards", self.data["boards"])

    def args(self, entry, board):
        """Arguments with `use:` resolved, `repeat:` expanded, board values chosen."""
        result = []
        for raw in entry.get("args", []):
            arg = dict(self.data["params"].get(raw.get("use"), {}))
            arg.update(raw)
            arg.setdefault("name", raw.get("use"))
            for key in ("range", "values"):
                if isinstance(arg.get(key), dict):
                    arg[key] = arg[key].get(board)
            if arg.get("repeat") == "motors":
                for n in range(self.motors(board)):
                    copy = dict(arg)
                    copy["name"] = "{}[{}]".format(arg["name"], n + 1)
                    result.append(copy)
            else:
                result.append(arg)
        return result


def allowed(arg, board):
    """(low, high, extra values) allowed for one argument; low/high may be None."""
    extra = []
    if arg.get("all") not in (None, False):
        extra.append(arg["all"])
    if arg.get("range"):
        return arg["range"][0], arg["range"][1], extra
    values = [v["value"] for v in arg.get("values") or []
              if board in v.get("boards", [board])]
    if values and all(isinstance(v, (int, float)) for v in values):
        return min(values), max(values), extra
    if arg.get("type") == "bool":
        return 0, 1, extra
    return None, None, extra


def describe_allowed(arg, board):
    low, high, extra = allowed(arg, board)
    if low is None:
        return "範囲の指定なし"
    text = "{}〜{}".format(low, high)
    if extra:
        text += " と " + ", ".join(str(e) for e in extra)
    return text
