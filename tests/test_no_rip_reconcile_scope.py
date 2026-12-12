"""A run with rip-up switched off gives its final reconciliation no rip
authority of its own.

The reconciliation used to grant itself --rip-existing-nets over the
pre-existing nets that boxed a failed net in (#103 hints, the #572 lap
harvest, the #1763 finer-grid rung), whatever the caller said. Those nets
then joined the sub-run as nets of the run, and its passes could re-lay
their copper: a dangling stub of a net outside --nets came back on another
layer, another net gained a short segment. A caller who passed
--max-ripup 0 asked for no copper of another net to change; such a run also
registers no pre-existing net as a main-pass rip candidate.

The board: NET_A from (5,6) to (25,6) on F.Cu only, walled by a dangling
NET_B stub from (15,1) down to the board edge. NET_A cannot route; NET_B's
blocker hint is what the reconciliation used to take as authority.

  python -m pytest -q tests/test_no_rip_reconcile_scope.py
"""
import os
import re
import subprocess
import sys
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NETS = {"": 0, "NET_A": 1, "NET_B": 2}


def _u():
    return str(uuid.uuid4())


def _seg(x1, y1, x2, y2, net):
    return (f'\t(segment (start {x1} {y1}) (end {x2} {y2}) (width 0.2) (layer "F.Cu") '
            f'(net {NETS[net]}) (uuid "{_u()}"))\n')


def _fp(ref, x, y, net):
    return (f'\t(footprint "T:PAD" (layer "F.Cu") (uuid "{_u()}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 0) (layer "F.SilkS") '
            f'(uuid "{_u()}"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu" '
            f'"F.Paste" "F.Mask") (net {NETS[net]} "{net}") (uuid "{_u()}"))\n\t)\n')


def write_board(d):
    w, h = 30, 12
    items = [_fp("A1", 5, 6, "NET_A"), _fp("A2", 25, 6, "NET_A"),
             _fp("B1", 15, 1.0, "NET_B"), _fp("B2", 28, 10.5, "NET_B"),
             _seg(15, 1.0, 15, 11.7, "NET_B")]       # the wall: dangling at the edge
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
    path = os.path.join(d, 'wall.kicad_pcb')
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(pcb)
    return path


def copper(path, net):
    """The net's tracks and vias by geometry (uuids differ run to run)."""
    with open(path, encoding='utf-8') as fh:
        text = fh.read()
    out = set()
    for m in re.finditer(r'\((segment|via)\s(.*?)\(uuid', text, re.S):
        body = m.group(2)
        if re.search(r'\(net %d\)' % NETS[net], body):
            out.add((m.group(1), re.sub(r'\s+', ' ', body).strip()))
    return out


def route(board, env_extra, *extra):
    out = board.replace('.kicad_pcb', '_out.kicad_pcb')
    env = dict(os.environ, PYTHONUTF8='1', **env_extra)
    env.pop('KICAD_RECONCILE_RIP_ESCALATION', None)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'py_router', 'route.py'),
                        board, out, '--nets', 'NET_A', '--layers', 'F.Cu',
                        '--clearance', '0.2', '--track-width', '0.2',
                        '--escalation', 'off', '--no-fix-drc-settings', *extra],
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', env=env, timeout=600)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    return out, r.stdout + r.stderr


@pytest.mark.integration
@pytest.mark.parametrize("env_extra", [{}, {'KICAD_RIP_PREEXISTING': '0'}],
                         ids=["max-ripup-0", "max-ripup-0+no-candidacy"])
def test_no_rip_run_grants_no_reconcile_authority(tmp_path, env_extra):
    board = write_board(str(tmp_path))
    out, log = route(board, env_extra, '--max-ripup', '0')
    assert "Final reconciliation: retrying 1" in log, log[-3000:]   # the case is reached
    assert "registered as main-pass rip candidates" not in log
    assert "Reconciliation rip authority (#103)" not in log, log[-3000:]
    assert "with rip authority over" not in log
    assert "Reconciliation rip-escalation DISABLED (--max-ripup 0)" in log
    assert copper(out, "NET_B") == copper(board, "NET_B")


@pytest.mark.integration
def test_rip_on_run_still_grants_it(tmp_path):
    """The control: rip-up on (KRT's --max-ripup), candidacy off: the
    reconciliation still takes the hint, as before."""
    board = write_board(str(tmp_path))
    _out, log = route(board, {'KICAD_RIP_PREEXISTING': '0'})
    assert "Reconciliation rip authority (#103): --rip-existing-nets over " \
           "hinted blockers NET_B" in log, log[-3000:]
