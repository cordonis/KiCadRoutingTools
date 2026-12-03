"""The board's predefined via sizes, for a failure hint.

route.py starts a via nobody asked for at the board's Default net-class via
(#1795). A board often predefines smaller vias too (Board Setup > Pre-defined
Sizes, the .kicad_pro ``via_dimensions``), and its fanout may already use them.
When a net then fails, nothing said that a via the board itself offers was
never tried. ``smaller_via_hint`` names those vias so the next run can pass
``--via-size/--via-drill``; the run itself is not changed.
"""
import json
import os

_SAID = set()   # one hint per process: later passes re-read the OUTPUT board


def _rules(pcb_path):
    pro = os.path.splitext(pcb_path)[0] + '.kicad_pro'
    try:
        with open(pro, encoding='utf-8') as fh:
            ds = (json.load(fh).get('board') or {}).get('design_settings') or {}
    except (OSError, ValueError):
        return [], {}
    return ds.get('via_dimensions') or [], ds.get('rules') or {}


def predefined_vias(pcb_path):
    """``[(diameter, drill), ...]`` the board predefines (mm), smallest first,
    each at or above its Board Setup minimum via diameter and hole size. The
    0/0 row KiCad keeps for "use the net class" is skipped."""
    dims, rules = _rules(pcb_path)
    min_d = float(rules.get('min_via_diameter') or 0)
    min_h = float(rules.get('min_through_hole_diameter') or 0)
    out = set()
    for d in dims:
        try:
            dia, drill = float(d.get('diameter') or 0), float(d.get('drill') or 0)
        except (AttributeError, TypeError, ValueError):
            continue
        if dia > 0 and drill > 0 and drill < dia and dia >= min_d - 1e-9 \
                and drill >= min_h - 1e-9:
            out.add((round(dia, 4), round(drill, 4)))
    return sorted(out)


def smaller_via_hint(pcb_path, via_size, via_drill):
    """A hint line when the board predefines a via smaller than the one the
    run used, else None; None too when this process already gave it."""
    if not pcb_path or not via_size:
        return None
    smaller = [v for v in predefined_vias(pcb_path) if v[0] < via_size - 1e-9]
    key = (via_size, via_drill, tuple(smaller))
    if not smaller or key in _SAID:
        return None
    sizes = ', '.join(f"{d:g}/{h:g}" for d, h in smaller)
    d, h = smaller[-1]
    _SAID.add(key)
    return (f"Hint: this run used the Default net-class via {via_size:g}/{via_drill:g}mm; "
            f"the board also predefines {sizes}mm (Board Setup > Pre-defined Sizes). "
            f"If a failed net had no room for a via, retry with "
            f"--via-size {d:g} --via-drill {h:g}.")
