#!/usr/bin/env python3
"""The kicad-cli oracle on a kicad-cli without `--refill-zones` (KiCad 9).

`kicad-cli pcb drc --refill-zones` is KiCad 10's. KiCad 9's kicad-cli rejects
the flag ("Unknown argument: --refill-zones", exit 1, no report), so every
oracle call returned None and check_connected's KiCad cross-check never ran,
saying only "DRC timeout, bad exit, or unreadable output". Dropping the flag is
no fix: KiCad 9's DRC does not refill by itself and grades the stored fill,
stale or absent on a routed board. So on such a kicad-cli a staged copy is
refilled through pcbnew (kicad_exact_fill.write_filled_board) and the DRC runs
without the flag.

No KiCad needed: a fake kicad-cli plays KiCad 9 (no flag) or KiCad 10, reports
one unconnected item on a board with no fill and none on a filled one, and
logs its arguments; the pcbnew refill is replaced by one that writes a fill
marker (or fails, for the failure case).

  1. the probe: KiCad 9's --help has no flag -> False, KiCad 10's -> True,
     asked once per binary;
  2. kicad_oracle.kicad_unconnected on KiCad 9: the refill runs on a staged
     copy (the input file is unchanged), the DRC is called without the flag,
     and the fresh fill is graded (no item), where the stored fill gives one;
  3. a failed refill: None, and `failure['why']` names the missing flag and
     the refill's reason;
  4. KiCad 10: the flag is passed and nothing is refilled through pcbnew;
  5. py_tools/kicad_unconnected on KiCad 9: count 0, input unchanged;
  6. check_connected on a zoned board with the refill failing: the status line
     says DID NOT RUN and names the cause.

    python3 tests/test_kicad9_refill_zones.py
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'py_router'))
sys.path.insert(0, os.path.join(ROOT, 'py_tools'))

import kicad_oracle as ko  # noqa: E402
import kicad_exact_fill as kf  # noqa: E402
import kicad_unconnected as ku  # noqa: E402

FAILS = []
FILL_MARK = '(filled_polygon (layer "F.Cu") (pts (xy 0 0) (xy 1 0) (xy 1 1)))'


def check(name, ok, detail=''):
    print(f"  {'PASS' if ok else 'FAIL'}: {name}" + (f" ({detail})" if detail else ''))
    if not ok:
        FAILS.append(name)


FAKE = r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ['FAKE_KC_LOG'], 'a') as f:
    f.write(json.dumps(args) + '\n')
nine = os.environ['FAKE_KC_MODE'] == '9'
usage = ('Usage: drc [--help] [--output OUTPUT_FILE] [--format FORMAT] [--severity-all]'
         + ('' if nine else ' [--refill-zones]') + ' INPUT_FILE')
if args[:2] == ['pcb', 'drc'] and '--help' in args:
    print(usage)
    sys.exit(0)
if nine and '--refill-zones' in args:
    sys.stderr.write('Unknown argument: --refill-zones\n' + usage + '\n')
    sys.exit(1)
out = args[args.index('-o' if '-o' in args else '--output') + 1]
board = next(a for a in args if a.endswith('.kicad_pcb'))
filled = '--refill-zones' in args or '(filled_polygon' in open(board).read()
items = [] if filled else [{'items': [
    {'description': 'Pad 1 [SIG_A] of R1 on F.Cu', 'pos': {'x': 1.0, 'y': 2.0}},
    {'description': 'Pad 2 [SIG_A] of R2 on F.Cu', 'pos': {'x': 5.0, 'y': 2.0}}]}]
json.dump({'unconnected_items': items, 'violations': []}, open(out, 'w'))
sys.exit(0)
'''


def fake_cli(td):
    script = os.path.join(td, 'fake_kicad_cli.py')
    with open(script, 'w') as f:
        f.write(FAKE)
    if os.name == 'nt':
        exe = os.path.join(td, 'kicad-cli.cmd')
        with open(exe, 'w') as f:
            f.write(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = os.path.join(td, 'kicad-cli')
        with open(exe, 'w') as f:
            f.write(f'#!{sys.executable}\n' + FAKE)
        os.chmod(exe, 0o755)
    return exe


def board(td, name='b'):
    """A board with a zone outline and no fill, with its project beside it."""
    p = os.path.join(td, name + '.kicad_pcb')
    with open(p, 'w') as f:
        f.write('(kicad_pcb (version 20240108) (generator "test")\n'
                '  (zone (net 1) (net_name "GND") (layer "F.Cu")\n'
                '    (polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10))))\n)\n')
    with open(os.path.join(td, name + '.kicad_pro'), 'w') as f:
        json.dump({'board': {'design_settings': {}}}, f)
    return p


class Refill:
    """Stands in for kicad_exact_fill.write_filled_board."""
    def __init__(self, ok=True):
        self.ok, self.calls = ok, []

    def __call__(self, board_file, dst_file, timeout=None, **_kw):
        self.calls.append((board_file, dst_file))
        if not self.ok:
            return kf.RefillStatus('refill_failed', 'rc=3 LoadBoard returned None')
        with open(board_file) as f:
            text = f.read()
        with open(dst_file, 'w') as f:
            f.write(text.replace('(polygon', FILL_MARK + ' (polygon', 1))
        return kf.RefillStatus('ok')


def unconnected(b, cli, why):
    """kicad_oracle.kicad_unconnected with a `failure` dict (before the fix it
    took none: then called without, and `why` stays empty)."""
    try:
        return ko.kicad_unconnected(b, cli, failure=why)
    except TypeError:
        return ko.kicad_unconnected(b, cli)


def calls(log):
    with open(log) as f:
        return [json.loads(line) for line in f if line.strip()]


def setup(td, mode):
    log = os.path.join(td, f'log{mode}.txt')
    open(log, 'w').close()
    os.environ['FAKE_KC_MODE'], os.environ['FAKE_KC_LOG'] = mode, log
    getattr(ko, '_REFILL_FLAG_CACHE', {}).clear()   # absent before the fix: the checks say so
    ko._UNCONNECTED_MEMO.clear()
    return log


def test_probe(td, cli):
    log = setup(td, '9')
    probe = getattr(ko, 'kicad_cli_refills_zones', None)
    check("kicad_oracle has the probe", probe is not None)
    if probe is None:
        return
    first, second = probe(cli), probe(cli)
    check("KiCad 9's kicad-cli: no --refill-zones", first is False and second is False)
    check("asked once per binary", len(calls(log)) == 1, f"{len(calls(log))} call(s)")
    setup(td, '10')
    check("KiCad 10's kicad-cli: --refill-zones", probe(cli) is True)


def test_oracle_kicad9(td, cli):
    log = setup(td, '9')
    b = board(td)
    before = open(b).read()
    refill = Refill()
    real, kf.write_filled_board = kf.write_filled_board, refill
    try:
        why = {}
        links = unconnected(b, cli, why)
    finally:
        kf.write_filled_board = real
    drc = [c for c in calls(log) if '--help' not in c]
    check("the fresh fill is graded: no unconnected item", links == [], f"{links} {why}")
    check("refilled once, on a staged copy, never the input",
          len(refill.calls) == 1 and refill.calls[0][0] != b
          and os.path.dirname(refill.calls[0][0]) != td, str(refill.calls))
    check("the input file is unchanged", open(b).read() == before)
    check("the DRC is called without --refill-zones",
          len(drc) == 1 and '--refill-zones' not in drc[0], str(drc))
    # the negative control: the stored (empty) fill, graded as KiCad 9's DRC does
    setup(td, '9')
    out = os.path.join(td, 'stored.json')
    os.system(f'"{cli}" pcb drc "{b}" --format json -o "{out}"')
    stored = len(json.load(open(out))['unconnected_items'])
    check("negative control: the stored fill gives an unconnected item", stored == 1,
          f"{stored}")


def test_refill_failure(td, cli):
    setup(td, '9')
    b = board(td, 'fail')
    real, kf.write_filled_board = kf.write_filled_board, Refill(ok=False)
    try:
        why = {}
        links = unconnected(b, cli, why)
    finally:
        kf.write_filled_board = real
    w = why.get('why', '')
    check("a failed refill returns None", links is None)
    check("failure['why'] names the missing flag and the refill's reason",
          'no --refill-zones' in w and 'refill_failed' in w, w)


def test_kicad10(td, cli):
    log = setup(td, '10')
    b = board(td, 'ten')
    refill = Refill()
    real, kf.write_filled_board = kf.write_filled_board, refill
    try:
        links = ko.kicad_unconnected(b, cli)
    finally:
        kf.write_filled_board = real
    drc = [c for c in calls(log) if '--help' not in c]
    check("KiCad 10: the flag is passed", len(drc) == 1 and '--refill-zones' in drc[0],
          str(drc))
    check("KiCad 10: no pcbnew refill", refill.calls == [], str(refill.calls))
    check("KiCad 10: graded", links == [], str(links))


def test_py_tools(td, cli):
    log = setup(td, '9')
    b = board(td, 'tools')
    before = open(b).read()
    refill = Refill()
    real, kf.write_filled_board = kf.write_filled_board, refill
    real_find, ku.find_kicad_cli = ku.find_kicad_cli, lambda: cli
    try:
        n, _items, err = ku.kicad_unconnected(b)
    finally:
        kf.write_filled_board, ku.find_kicad_cli = real, real_find
    drc = [c for c in calls(log) if '--help' not in c]
    check("py_tools/kicad_unconnected on KiCad 9: count 0", n == 0, f"{n} {err}")
    check("py_tools: input unchanged, DRC without the flag",
          open(b).read() == before and drc and '--refill-zones' not in drc[0], str(drc))


def test_check_connected_names_the_cause(td, cli):
    src = os.path.join(ROOT, 'kicad_files', 'lvds_converter_dualclk.kicad_pcb')
    if not os.path.isfile(src):
        check("check_connected: the zoned fixture exists", False, src)
        return
    setup(td, '9')
    b = os.path.join(td, 'zoned.kicad_pcb')
    shutil.copyfile(src, b)
    import check_connected as cc
    real, kf.write_filled_board = kf.write_filled_board, Refill(ok=False)
    real_env = os.environ.get('KICAD_CLI')
    os.environ['KICAD_CLI'] = cli
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            cc.run_connectivity_check(b)
    finally:
        kf.write_filled_board = real
        if real_env is None:
            os.environ.pop('KICAD_CLI', None)
        else:
            os.environ['KICAD_CLI'] = real_env
    line = next((ln.strip() for ln in buf.getvalue().splitlines()
                 if 'KiCad refill cross-check' in ln), '')
    check("check_connected: DID NOT RUN, naming the cause",
          'DID NOT RUN' in line and 'no --refill-zones' in line, line or '(no status line)')


if __name__ == '__main__':
    td = tempfile.mkdtemp(prefix='kicad9_refill_')
    try:
        cli = fake_cli(td)
        for t in (test_probe, test_oracle_kicad9, test_refill_failure, test_kicad10,
                  test_py_tools, test_check_connected_names_the_cause):
            print(f"--- {t.__name__}")
            t(td, cli)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    print(f"\n{'FAILED: ' + ', '.join(FAILS) if FAILS else 'PASS: the oracle refills where kicad-cli cannot'}")
    sys.exit(1 if FAILS else 0)
