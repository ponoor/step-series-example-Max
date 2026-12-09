# Working on the patches

`STEP400.maxpat` is the master. `STEP800.maxpat` is generated from it by `dev/gen_step800.py`. **Do not edit `STEP800.maxpat` by hand.** Fix the master and generate again.

The OSC specification is `spec/osc-commands.yaml` in the step-series-support repository, expected in the folder next to this one (`../step-series-support`). The scripts read it and never write it.

## What you need

- Max 9. Save the patches with Max 9; Max 8 writes the file in a different way and the diff becomes noisy.
- Python 3 with PyYAML. The `.venv` of step-series-support has both:
  - macOS / Linux: `../step-series-support/.venv/bin/python3`
  - Windows: `..\step-series-support\.venv\Scripts\python.exe`

## Workflow

1. Fix `STEP400.maxpat` in Max.
2. Save, and close the patch in Max.
3. Run `python dev/check.py --fix`. It applies the comment colors, generates `STEP800.maxpat`, and runs every check.
4. Look at the diff of both patches (`dev/preview.py` draws the changed patchers as SVG), then commit.

`python dev/check.py` without `--fix` only checks. It exits with a non-zero code if a check fails.

## Marks (`varname`)

A box in the master gets a scripting name (`varname`) when the generator or a check needs to find it. The prefix tells what it is:

| Prefix | Meaning |
|--------|---------|
| `arg__<address>__<n>` | The box feeds argument `n` (from 0) of the OSC command `<address>`, for example `arg__setDec__1`. The generator sets its range from the spec for STEP800. A second box for the same argument gets `__b`, `__c`. |
| `motorid__*` | A motor ID box. On STEP800 its maximum becomes 8, and a menu of IDs gets 1 to 8 and 255. |
| `only400__*` | The box exists only on STEP400. The generator deletes it and its lines (a subpatcher with everything in it). |
| `swap__*` | The box differs on STEP800. A single box gets its text or items from `board_text.yaml`; `swap__config` and `swap__status` get their subpatcher from `dev/parts/STEP800_parts.maxpat`. |
| `text__*` | A comment or message whose wording differs on STEP800. The text is in `board_text.yaml`. |
| `servorow__*` | The position list of the Servo tab. The generator adds a second row (motors 5 to 8) below the first. |
| `link__*` | The "Open Guide" buttons and their messages. |

Adding a box that needs a mark:

- `arg__` names: run `python dev/fix_varnames.py --board STEP400 STEP400.maxpat`. It names the boxes that feed a command argument and leaves boxes that already have a name.
- Other prefixes: add the box id and name to `dev/varnames_STEP400.yaml` (key: patcher path, then box id), then run `fix_varnames.py`. For `swap__*` and `text__*`, add the STEP800 wording to `dev/board_text.yaml` under the same name.
- Do not use names that Max numbers, such as `name[1]`, and keep names unique inside a patcher. `check.py` tests both.

## Comment colors

- A heading has a white background and black text.
- A sentence that ends with `.` uses the default colors (no background or text color is set).
- A comment with no background is left as it is.

`python dev/fix_colors.py STEP400.maxpat` applies the rule (`--dry-run` only counts). Do not put a `.` at the end of a heading.

## Scripts

| Script | What it does |
|--------|--------------|
| `check.py` | Runs all the checks below; `--fix` applies the colors and regenerates first. |
| `gen_step800.py` | Generates `STEP800.maxpat` from the master (`--out` chooses the file; the default is `dev/out/STEP800.maxpat`). |
| `lint.py` | Compares the patch with the OSC spec (addresses, argument ranges, replies) for one board and writes a report. |
| `fix_varnames.py` | Adds `arg__` and hand-picked marks to the master. |
| `fix_colors.py` | Applies the comment color rule. |
| `fix_ranges.py` | Gives number boxes the range of the command argument they feed, from the spec. |
| `add_links.py` | Added the "Open Guide" buttons to the master (one-time; it refuses to run twice). |
| `layout_check.py` | Checks that two versions of a patch differ only in allowed ways (positions, lines, box set). |
| `diff_boards.py` | Compares STEP400 with STEP800, and STEP800 with its last commit. |
| `preview.py` | Draws the changed patchers of two `.maxpat` versions as SVG. |
| `comments.py` | Exports every comment of a patch as a table, and writes edited texts back. |
| `maxpat.py`, `spec.py` | Libraries: read and write a patch in Max 9 format; read the spec. |
