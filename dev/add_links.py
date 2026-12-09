"""Add the "open guide" links to the tabs of STEP400.maxpat (E1-c, 2.2).

Copies the top-level link (textbutton + hidden message) into each tab with its own
text, URL and varname. Run once on the master; it refuses to run twice.

    python dev/add_links.py [STEP400.maxpat]
"""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import maxpat  # noqa: E402

BASE = "https://ponoor.com/docs/step-series/en/"
GUIDES = {
    "Config": [("Open Guide", "guides/communication-and-messages/")],
    "KVAL": [("Open Guide", "guides/voltage-and-current-mode/")],
    "CurrentMode": [("Open Guide", "guides/voltage-and-current-mode/")],
    "Motion": [("Open Guide", "guides/speed-profile-and-motions/")],
    # the second one is placed to the left of the first
    "Stop&HiZ": [("Motion Guide", "guides/speed-profile-and-motions/"),
                 ("Brake Guide", "guides/electromagnetic-brake/")],
    "Position": [("Open Guide", "guides/homing-and-position/")],
    "Homing": [("Open Guide", "guides/homing-and-position/")],
    "Sensor": [("Open Guide", "guides/homing-and-position/")],
    "Servo": [("Open Guide", "guides/servo-mode/")],
    "Alarms": [("Open Guide", "guides/alarms-and-protection/")],
}
GAP = 4.0


def srt(d):
    return dict(sorted(d.items()))


def main(path):
    patch = maxpat.load(path)
    root = patch.root
    btn, msg = root.boxes["obj-20"], root.boxes["obj-37"]
    if "varname" in btn.raw:
        sys.exit("already done")
    btn.set("varname", "link__top")
    msg.set("varname", "link__top_url")
    tabs = {b.text.split(" ", 1)[1]: b for b in root.boxes.values()
            if b.sub is not None and b.text.startswith("p ")}
    for tab, links in GUIDES.items():
        sub = tabs[tab].sub
        nxt = max(int(i.split("-")[1]) for i in sub.boxes) + 1
        x = btn.raw["patching_rect"][0]
        for n, (label, rest) in enumerate(links):
            bid, mid = "obj-%d" % nxt, "obj-%d" % (nxt + 1)
            nxt += 2
            # '&' is avoided in scripting names; two links of a tab get the guide's name
            name = "link__" + tab.replace("&", "")
            if len(links) > 1:
                name += "_" + label.split()[0].lower()
            b = copy.deepcopy(btn.raw)
            b.update(id=bid, text=label, texton=label, varname=name)
            m = copy.deepcopy(msg.raw)
            m.update(id=mid, varname=name + "_url", text=msg.raw["text"].replace(BASE, BASE + rest))
            assert BASE + rest in m["text"]
            rect = list(btn.raw["patching_rect"])
            rect[0] = x - n * (rect[2] + GAP)
            b["patching_rect"] = rect
            sub.raw["boxes"].append({"box": srt(b)})
            sub.raw["boxes"].append({"box": srt(m)})
            sub.raw["lines"].append({"patchline": {"destination": [mid, 0], "hidden": 1,
                                                   "source": [bid, 0]}})
    maxpat.write(path, patch)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "STEP400.maxpat")
