"""#1853: the octolinear smoothing keeps a `.kicad_dru` hole_clearance rule.

The router holds this run's copper off a hole at the rule
(`config.hole_rules`), but the smoothing that runs after it tested a
shortcut against NPTH holes at the flat NPTH floor only. A detour the router
had laid round a mounting hole's keep-out was collapsed back into the
straight track through it, and the step's own grade named the row.

The board: NET_A from (2,5) to (18,5) on F.Cu, an unplated 2.7 mm hole of a
mounting-hole footprint (library id MH_TEST:MH_NPTH_2p7) at (10,7.5), and a
rule holding copper 1.65 mm off the hole's wall. The straight track would
stand 1.05 mm from the wall. Checked with the rule unconditional and with
the condition form a board uses to name its mounting holes by library id.

  python -m pytest -q tests/test_hole_rule_smoothing.py
"""
import math
import os
import re
import subprocess
import sys
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NETS = {"": 0, "NET_A": 1}
HOLE = (10.0, 7.5, 2.7)
RULE_MM = 1.65


def _u():
    return str(uuid.uuid4())


def _pad_fp(ref, x, y, net):
    return (f'\t(footprint "T:PAD" (layer "F.Cu") (uuid "{_u()}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 0) (layer "F.SilkS") '
            f'(uuid "{_u()}"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu" "F.Paste" '
            f'"F.Mask") (net {NETS[net]} "{net}") (uuid "{_u()}"))\n\t)\n')


def _hole_fp(ref, x, y, d):
    return (f'\t(footprint "MH_TEST:MH_NPTH_2p7" (layer "F.Cu") (uuid "{_u()}") '
            f'(at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -3 0) (layer "F.SilkS") '
            f'(uuid "{_u()}"))\n'
            f'\t\t(pad "" np_thru_hole circle (at 0 0) (size {d} {d}) (drill {d}) '
            f'(layers "*.Cu" "*.Mask") (uuid "{_u()}"))\n\t)\n')


def write_board(d, condition):
    w, h = 20, 12
    items = [_pad_fp("A1", 2, 5, "NET_A"), _pad_fp("A2", 18, 5, "NET_A"),
             _hole_fp("H1", *HOLE)]
    edge = "".join(
        f'\t(gr_line (start {a} {b}) (end {c} {e}) (stroke (width 0.1) (type default)) '
        f'(layer "Edge.Cuts") (uuid "{_u()}"))\n'
        for a, b, c, e in [(0, 0, w, 0), (w, 0, w, h), (w, h, 0, h), (0, h, 0, 0)])
    pcb = ('(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")\n'
           '\t(general (thickness 1.6) (legacy_teardrops no))\n\t(paper "A4")\n'
           '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user) '
           '(5 "F.SilkS" user) (7 "B.SilkS" user) (1 "F.Mask" user) (3 "B.Mask" user) '
           '(13 "F.Paste" user) (15 "B.Paste" user))\n\t(setup (pad_to_mask_clearance 0))\n'
           + "".join(f'\t(net {i} "{n}")\n' for n, i in NETS.items())
           + "".join(items) + edge + ')\n')
    path = os.path.join(d, 'hole.kicad_pcb')
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(pcb)
    cond = f'\n    (condition "{condition}")' if condition else ''
    with open(os.path.join(d, 'hole.kicad_dru'), 'w', encoding='utf-8') as fh:
        fh.write('(version 1)\n(rule "mounting hole keep-out"\n'
                 f'    (constraint hole_clearance (min {RULE_MM}mm)){cond})\n')
    return path


def wall_gap(path):
    """The least distance from NET_A's track edges to the hole's wall."""
    with open(path, encoding='utf-8') as fh:
        text = fh.read()
    hx, hy, hd = HOLE
    best = math.inf
    for m in re.finditer(r'\(segment\s(.*?)\(uuid', text, re.S):
        b = m.group(1)
        if not re.search(r'\(net %d\)' % NETS["NET_A"], b):
            continue
        sx, sy = map(float, re.search(r'\(start ([\d.-]+) ([\d.-]+)\)', b).groups())
        ex, ey = map(float, re.search(r'\(end ([\d.-]+) ([\d.-]+)\)', b).groups())
        w = float(re.search(r'\(width ([\d.]+)\)', b).group(1))
        dx, dy = ex - sx, ey - sy
        L2 = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((hx - sx) * dx + (hy - sy) * dy) / L2)) if L2 else 0.0
        best = min(best, math.hypot(hx - (sx + t * dx), hy - (sy + t * dy)) - hd / 2 - w / 2)
    return best


@pytest.mark.integration
@pytest.mark.parametrize("condition", [
    "",
    "A.Type == 'Pad' && A.memberOfFootprint('MH_TEST:*')",
], ids=["unconditional", "library-id"])
def test_smoothing_keeps_the_hole_rule(tmp_path, condition):
    board = write_board(str(tmp_path), condition)
    out = board.replace('.kicad_pcb', '_out.kicad_pcb')
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'py_router', 'route.py'),
                        board, out, '--nets', 'NET_A', '--layers', 'F.Cu',
                        '--clearance', '0.2', '--track-width', '0.2',
                        '--escalation', 'off', '--no-fix-drc-settings', '--max-ripup', '0'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace',
                       env=dict(os.environ, PYTHONUTF8='1'), timeout=600)
    log = r.stdout + r.stderr
    assert r.returncode == 0, log[-3000:]
    assert "Single-ended:  1/1 routed" in log, log[-3000:]
    assert "hole_clearance min 1.65 mm: routed tracks and vias are kept" in log
    assert "of this step's copper stand inside it" not in log, log[-3000:]
    assert wall_gap(out) >= RULE_MM - 1e-4, wall_gap(out)
