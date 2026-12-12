"""--rip-only-nets: rip-up stays among the nets of --nets.

With rip-up on, a run used to rip and re-route copper of nets outside
--nets: a small pre-existing net that blocked a routed net was a rip
candidate, and the final reconciliation granted itself authority over the
blockers its hints named. --rip-only-nets makes every net outside --nets
hands-off for every pass that picks a net to rip, as a net --nets negates
is (#1621).

The board: NET_A from (5,6) to (25,6) on F.Cu only, walled by a dangling
NET_B stub from (15,1) down to the board edge. With rip-up on, the run rips
NET_B and re-lays it round NET_A; with --rip-only-nets it leaves NET_B as
it is and NET_A stays open. NET_C, left of the wall, routes either way: with
the option it is a net of the step, so the final reconciliation (which
retries NET_A alone, on the board read back from the file) must still count
only NET_B hands-off.

  python -m pytest -q tests/test_rip_only_nets.py
"""
import os
import re
import subprocess
import sys
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NETS = {"": 0, "NET_A": 1, "NET_B": 2, "NET_C": 3}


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
             _fp("C1", 3, 3, "NET_C"), _fp("C2", 9, 3, "NET_C"),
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


def route(board, tag, *extra, nets=('NET_A',)):
    out = board.replace('.kicad_pcb', f'_{tag}.kicad_pcb')
    env = dict(os.environ, PYTHONUTF8='1')
    for k in ('KICAD_RIP_PREEXISTING', 'KICAD_RECONCILE_RIP_ESCALATION', 'KICAD_FINALIZE_RIP'):
        env.pop(k, None)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'py_router', 'route.py'),
                        board, out, '--nets', *nets, '--layers', 'F.Cu',
                        '--clearance', '0.2', '--track-width', '0.2',
                        '--escalation', 'off', '--no-fix-drc-settings', *extra],
                       capture_output=True, text=True, encoding='utf-8',
                       errors='replace', env=env, timeout=600)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    return out, r.stdout + r.stderr


@pytest.mark.integration
def test_rip_on_rips_the_other_net(tmp_path):
    """The control: without the option the run rips NET_B to route NET_A."""
    board = write_board(str(tmp_path))
    out, log = route(board, 'default')
    assert "PRE-EXISTING rip: 'NET_B'" in log, log[-3000:]
    assert "Single-ended:  1/1 routed" in log
    assert copper(out, "NET_B") != copper(board, "NET_B")


@pytest.mark.integration
def test_rip_only_nets_leaves_it(tmp_path):
    board = write_board(str(tmp_path))
    out, log = route(board, 'only', '--rip-only-nets', nets=('NET_A', 'NET_C'))
    # the step, and the reconciliation's sub-run with the step's scope
    assert log.count("Rip-up limited to --nets (--rip-only-nets): 1 other net(s) "
                     "hands-off") == 2, log[-3000:]
    assert "registered as main-pass rip candidates" not in log
    assert "PRE-EXISTING rip" not in log
    assert "Reconciliation rip authority" not in log
    assert "with rip authority over" not in log
    assert "Final reconciliation: retrying 1" in log, log[-3000:]   # the reconcile ran
    assert copper(out, "NET_B") == copper(board, "NET_B")


@pytest.mark.integration
def test_explicit_rip_existing_still_honoured(tmp_path):
    """An operator's --rip-existing-nets names nets that may still be ripped."""
    board = write_board(str(tmp_path))
    _out, log = route(board, 'named', '--rip-only-nets', '--rip-existing-nets', 'NET_B')
    assert "PRE-EXISTING rip: 'NET_B'" in log, log[-3000:]
