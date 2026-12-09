"""Apply the colour rule for comments (2026-12-09, Horio):

- A heading (a comment with a background colour whose text does not end with ".")
  gets a white background and black text.
- A sentence (a comment whose text ends with ".") uses the default colours:
  its background and text colours are removed.
- A comment with no background colour is left alone (the red caution keeps
  its text colour). Labels listed in PLAIN are treated as sentences.

    python dev/fix_colors.py STEP400.maxpat [--dry-run]
"""
import argparse

import maxpat

BG_COLOR = [1.0, 1.0, 1.0, 1.0]
TEXT_COLOR = [0.0, 0.0, 0.0, 1.0]
# Short labels that are not headings although they have a background.
PLAIN = {"resend"}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("patch")
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args()
    patch = maxpat.load(options.patch)
    headings = sentences = 0
    for box in patch.boxes():
        if box.maxclass != "comment" or "bgcolor" not in box.raw:
            continue
        text = str(box.raw.get("text", "")).strip()
        if text.endswith(".") or text in PLAIN:
            box.raw.pop("bgcolor", None)
            box.raw.pop("textcolor", None)
            sentences += 1
        else:
            box.set("bgcolor", list(BG_COLOR))
            box.set("textcolor", list(TEXT_COLOR))
            headings += 1
    if not options.dry_run:
        maxpat.write(options.patch, patch)
    print("{} headings, {} sentences {}".format(
        headings, sentences, "would change" if options.dry_run else "changed"))


if __name__ == "__main__":
    main()
