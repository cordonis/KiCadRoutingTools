"""A failed run whose via came from the Default net class names the board's
smaller predefined vias (Board Setup > Pre-defined Sizes).

The board: net SIG from a pad on F.Cu to a pad on B.Cu, the F.Cu pad inside a
ring of another net's F.Cu copper. A 0.4/0.2 via fits inside the ring, the
Default class 0.6/0.3 does not, and the board predefines 0.4/0.2.

  python -m pytest -q tests/test_predefined_via_hint.py
"""
import json
import os
import subprocess
import sys
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'py_router'))
import predefined_vias as PV  # noqa: E402

NETS = {"": 0, "SIG": 1, "OTHER": 2}


def _u():
    return str(uuid.uuid4())


def _seg(x1, y1, x2, y2, net):
    return (f'\t(segment (start {x1} {y1}) (end {x2} {y2}) (width 0.2) (layer "F.Cu") '
            f'(net {NETS[net]}) (uuid "{_u()}"))\n')


def _fp(ref, x, y, layer, net):
    side = layer[0]
    return (f'\t(footprint "T:PAD" (layer "{layer}") (uuid "{_u()}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 0) (layer "{side}.SilkS") '
            f'(uuid "{_u()}"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "{layer}" '
            f'"{side}.Paste" "{side}.Mask") (net {NETS[net]} "{net}") (uuid "{_u()}"))\n\t)\n')


def write_board(d, vias=((0.4, 0.2), (0.6, 0.3)), min_via=0.4):
    h = 0.55                       # ring centre line: its edge 0.45 mm from the pad centre
    cx, cy = 10, 10
    ring = [_seg(cx - h, cy - h, cx + h, cy - h, "OTHER"),
            _seg(cx + h, cy - h, cx + h, cy + h, "OTHER"),
            _seg(cx + h, cy + h, cx - h, cy + h, "OTHER"),
            _seg(cx - h, cy + h, cx - h, cy - h, "OTHER"),
            _seg(cx + h, cy, 16, cy, "OTHER")]
    items = [_fp("A1", cx, cy, "F.Cu", "SIG"), _fp("B1", 20, 10, "B.Cu", "SIG"),
             _fp("C1", 16, 10, "F.Cu", "OTHER")] + ring
    edge = "".join(
        f'\t(gr_line (start {a} {b}) (end {c} {e}) (stroke (width 0.1) (type default)) '
        f'(layer "Edge.Cuts") (uuid "{_u()}"))\n'
        for a, b, c, e in [(0, 0, 30, 0), (30, 0, 30, 20), (30, 20, 0, 20), (0, 20, 0, 0)])
    pcb = ('(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")\n'
           '\t(general (thickness 1.6) (legacy_teardrops no))\n\t(paper "A4")\n'
           '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user) '
           '(5 "F.SilkS" user) (7 "B.SilkS" user) (1 "F.Mask" user) (3 "B.Mask" user) '
           '(13 "F.Paste" user) (15 "B.Paste" user))\n\t(setup (pad_to_mask_clearance 0))\n'
           + "".join(f'\t(net {i} "{n}")\n' for n, i in NETS.items())
           + "".join(items) + edge + ')\n')
    path = os.path.join(d, 'vias.kicad_pcb')
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(pcb)
    pro = {"board": {"design_settings": {
               "rules": {"min_clearance": 0.2, "min_track_width": 0.2,
                         "min_via_diameter": min_via, "min_through_hole_diameter": 0.2,
                         "min_via_annular_width": 0.1},
               "via_dimensions": [{"diameter": 0.0, "drill": 0.0}]
               + [{"diameter": a, "drill": b} for a, b in vias],
               "track_widths": [0.0, 0.2]}},
           "net_settings": {"classes": [{"name": "Default", "clearance": 0.2,
                                         "track_width": 0.2, "via_diameter": 0.6,
                                         "via_drill": 0.3}], "meta": {"version": 4}},
           "meta": {"filename": "vias.kicad_pro", "version": 3}}
    with open(os.path.join(d, 'vias.kicad_pro'), 'w', encoding='utf-8') as fh:
        json.dump(pro, fh)
    return path


def test_predefined_vias_reads_the_board(tmp_path):
    p = write_board(str(tmp_path), vias=((0.4, 0.2), (0.6, 0.3), (0.3, 0.15)))
    # 0/0 (use the class) skipped; 0.3/0.15 is below the 0.4 minimum via diameter
    assert PV.predefined_vias(p) == [(0.4, 0.2), (0.6, 0.3)]


def test_hint_names_a_smaller_via_once(tmp_path):
    p = write_board(str(tmp_path))
    PV._SAID.clear()
    h = PV.smaller_via_hint(p, 0.6, 0.3)
    assert h and "0.4/0.2mm" in h and "--via-size 0.4 --via-drill 0.2" in h
    assert PV.smaller_via_hint(p, 0.6, 0.3) is None          # said once per process


def test_no_hint_without_a_smaller_via(tmp_path):
    p = write_board(str(tmp_path), vias=((0.6, 0.3), (0.8, 0.4)))
    PV._SAID.clear()
    assert PV.smaller_via_hint(p, 0.6, 0.3) is None


def _route(board, *extra):
    out = board.replace('.kicad_pcb', '_out.kicad_pcb')
    env = dict(os.environ, KICAD_RIP_PREEXISTING='0', PYTHONUTF8='1')
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'py_router', 'route.py'), board, out,
                        '--nets', 'SIG', '--clearance', '0.2', '--track-width', '0.2',
                        '--escalation', 'off', '--no-fix-drc-settings', '--max-ripup', '0',
                        *extra], capture_output=True, text=True, env=env, timeout=600)
    return r.stdout + r.stderr


@pytest.mark.integration
def test_failed_run_names_the_predefined_via(tmp_path):
    log = _route(write_board(str(tmp_path)))
    assert "Single-ended:  0/1 routed" in log
    assert log.count("the board also predefines 0.4/0.2mm") == 1
    # the hint's own advice routes the net, and an explicit via gives no hint
    log2 = _route(write_board(str(tmp_path)), '--via-size', '0.4', '--via-drill', '0.2')
    assert "Single-ended:  1/1 routed" in log2
    assert "predefines" not in log2
