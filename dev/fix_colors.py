"""Give every comment that sets a background colour but no text colour a dark grey
text colour (Max 9's default text colour is light, so such comments are unreadable).

    python dev/fix_colors.py STEP400.maxpat [--dry-run]

A comment with only a text colour (the red caution) is left alone.
"""
import argparse

import maxpat

TEXT_COLOR = [0.2, 0.2, 0.2, 1.0]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("patch")
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args()
    patch = maxpat.load(options.patch)
    n = 0
    for box in patch.boxes():
        if box.maxclass == "comment" and "bgcolor" in box.raw and "textcolor" not in box.raw:
            box.set("textcolor", list(TEXT_COLOR))
            n += 1
    if not options.dry_run:
        maxpat.write(options.patch, patch)
    print("{} comments {}".format(n, "would change" if options.dry_run else "changed"))


if __name__ == "__main__":
    main()
