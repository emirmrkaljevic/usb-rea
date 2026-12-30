"""Technical drafting SVG templates for common USB device types.

Every diagram uses CSS custom properties (--ink, --paper, --faint, --hair) so the
same SVG switches cleanly between the light (warm paper) and dark (warm charcoal)
themes without re-rendering.
"""
from __future__ import annotations

import math
from typing import Iterable

DEVICE_TYPES = ("fan", "lamp", "mouse", "headset", "lcd", "psu", "keypad", "generic")

_INK = "var(--ink)"
_PAPER = "var(--paper)"
_FAINT = "var(--faint)"
_HAIR = "var(--hair)"


def _rot(p: tuple[float, float], a: float, c: tuple[float, float]) -> tuple[float, float]:
    s, co = math.sin(a), math.cos(a)
    x, y = p
    return (c[0] + x * co - y * s, c[1] + x * s + y * co)


def _pt(p: tuple[float, float]) -> str:
    return f"{p[0]:.1f} {p[1]:.1f}"


def _construction_circle(cx: float, cy: float, r: float, *, ticks: bool = True,
                         yb: float | None = None) -> list[str]:
    out = [
        f'<circle fill="none" cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 1.30:.1f}" '
        f'stroke="{_FAINT}" stroke-width="0.7" stroke-dasharray="1.5 5"/>',
        f'<circle fill="none" cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 1.17:.1f}" '
        f'stroke="{_FAINT}" stroke-width="0.6"/>',
    ]
    span = r * 1.46
    out.append(
        f'<line x1="{cx - span:.1f}" y1="{cy:.1f}" x2="{cx + span:.1f}" y2="{cy:.1f}" '
        f'stroke="{_FAINT}" stroke-width="0.7" stroke-dasharray="14 4 2 4"/>'
    )
    bottom = yb if yb is not None else cy + span
    out.append(
        f'<line x1="{cx:.1f}" y1="{cy - span:.1f}" x2="{cx:.1f}" y2="{bottom:.1f}" '
        f'stroke="{_FAINT}" stroke-width="0.7" stroke-dasharray="14 4 2 4"/>'
    )
    if ticks:
        rc = r * 1.30
        for i in range(72):
            ang = math.radians(i * 5)
            r2 = rc + (9.0 if i % 6 == 0 else (6.0 if i % 3 == 0 else 3.5))
            x1, y1 = cx + rc * math.cos(ang), cy + rc * math.sin(ang)
            x2, y2 = cx + r2 * math.cos(ang), cy + r2 * math.sin(ang)
            out.append(
                f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                f'stroke="{_HAIR}" stroke-width="0.6"/>'
            )
    return out


def _dim_bar(x1: float, x2: float, y_top: float, y_bar: float) -> list[str]:
    return [
        f'<line x1="{x1:.1f}" y1="{y_top:.1f}" x2="{x1:.1f}" y2="{y_bar + 6:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>',
        f'<line x1="{x2:.1f}" y1="{y_top:.1f}" x2="{x2:.1f}" y2="{y_bar + 6:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>',
        f'<line x1="{x1:.1f}" y1="{y_bar:.1f}" x2="{x2:.1f}" y2="{y_bar:.1f}" stroke="{_HAIR}" stroke-width="0.7"/>',
        f'<line x1="{x1 - 4:.1f}" y1="{y_bar + 4:.1f}" x2="{x1 + 4:.1f}" y2="{y_bar - 4:.1f}" stroke="{_HAIR}" stroke-width="0.9"/>',
        f'<line x1="{x2 - 4:.1f}" y1="{y_bar + 4:.1f}" x2="{x2 + 4:.1f}" y2="{y_bar - 4:.1f}" stroke="{_HAIR}" stroke-width="0.9"/>',
    ]


def _fan_blade(c: tuple[float, float], a: float, r: float) -> str:
    k = r / 150.0
    p = lambda x, y: _rot((x * k, y * k), a, c)
    r0 = 20.0 * k
    p_root_l = p(-9, -r0 / k * 0.92)
    c1 = p(-34, -62)
    c2 = p(-40, -112)
    tip_l = p(-14, -140)
    tip_r = p(16, -132)
    c3 = p(44, -104)
    c4 = p(30, -58)
    root_r = p(11, -19)
    return (
        f"M {_pt(p_root_l)} "
        f"C {_pt(c1)} {_pt(c2)} {_pt(tip_l)} "
        f"C {_pt(p(-4, -146))} {_pt(p(8, -144))} {_pt(tip_r)} "
        f"C {_pt(c3)} {_pt(c4)} {_pt(root_r)} "
        f"A {r0:.1f} {r0:.1f} 0 0 0 {_pt(p_root_l)} Z"
    )


def _fan_svg() -> str:
    cx, cy, r, sw = 300.0, 290.0, 150.0, 1.1
    k = r / 150.0
    out = _construction_circle(cx, cy, r, yb=cy + r * 2.05)
    # outer shroud rings
    out.append(f'<circle fill="none" cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}"/>')
    out.append(f'<circle fill="none" cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.945:.1f}" stroke="{_INK}" stroke-width="{sw * 0.7:.2f}"/>')
    out.append(f'<circle fill="none" cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.905:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>')
    # five swept blades
    for i in range(5):
        ang = math.radians(i * 72 - 8)
        out.append(
            f'<path d="{_fan_blade((cx, cy), ang, r)}" fill="{_PAPER}" '
            f'stroke="{_INK}" stroke-width="{sw:.2f}" stroke-linejoin="round"/>'
        )
        p1 = _rot((2 * k, -30 * k), ang, (cx, cy))
        p2 = _rot((6 * k, -118 * k), ang, (cx, cy))
        out.append(f'<line x1="{p1[0]:.1f}" y1="{p1[1]:.1f}" x2="{p2[0]:.1f}" y2="{p2[1]:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>')
    # center hub
    out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.15:.1f}" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.105:.1f}" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r * 0.035:.1f}" fill="{_INK}"/>')
    # neck
    nw = 13.0 * k
    top = cy + r + 1.0
    ny2 = cy + r * 1.50
    out.append(
        f'<path d="M {cx - nw:.1f} {top:.1f} L {cx - nw:.1f} {ny2 - 10 * k:.1f} '
        f'Q {cx - nw:.1f} {ny2:.1f} {cx - nw + 10 * k:.1f} {ny2:.1f} '
        f'L {cx + nw - 10 * k:.1f} {ny2:.1f} Q {cx + nw:.1f} {ny2:.1f} {cx + nw:.1f} {ny2 - 10 * k:.1f} '
        f'L {cx + nw:.1f} {top:.1f}" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>'
    )
    out.append(
        f'<line x1="{cx - nw + 4 * k:.1f}" y1="{top + 8 * k:.1f}" '
        f'x2="{cx - nw + 4 * k:.1f}" y2="{ny2 - 12 * k:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>'
    )
    # base
    bw, bh = 176.0 * k, 40.0 * k
    bx, by = cx - bw / 2, ny2
    out.append(
        f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
        f'rx="{9 * k:.1f}" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>'
    )
    out.append(
        f'<line x1="{bx + 8 * k:.1f}" y1="{by + bh - 7 * k:.1f}" '
        f'x2="{bx + bw - 8 * k:.1f}" y2="{by + bh - 7 * k:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>'
    )
    for j, dx in enumerate((-34, 0, 34)):
        bxx = cx + dx * k
        byy = by + bh / 2 - 1 * k
        if j == 2:
            out.append(f'<circle cx="{bxx:.1f}" cy="{byy:.1f}" r="{6.5 * k:.1f}" fill="{_INK}"/>')
        else:
            out.append(
                f'<circle cx="{bxx:.1f}" cy="{byy:.1f}" r="{6.5 * k:.1f}" '
                f'fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 0.9:.2f}"/>'
            )
    out.extend(_dim_bar(bx, bx + bw, by + bh + 8, by + bh + 40))
    return "\n".join(out)


def _lamp_svg() -> str:
    cx, cy, r, sw = 300.0, 265.0, 138.0, 1.15
    out = _construction_circle(cx, cy, r, yb=595.0)
    # faint light cone hairlines below shade
    out.append(f'<line x1="{cx - 98:.1f}" y1="{cy + 42:.1f}" x2="{cx - 148:.1f}" y2="{cy + 165:.1f}" stroke="{_FAINT}" stroke-width="0.7" stroke-dasharray="3 5"/>')
    out.append(f'<line x1="{cx + 98:.1f}" y1="{cy + 42:.1f}" x2="{cx + 148:.1f}" y2="{cy + 165:.1f}" stroke="{_FAINT}" stroke-width="0.7" stroke-dasharray="3 5"/>')
    # lamp dome shade
    out.append(
        f'<path d="M {cx - 118:.1f} {cy + 36:.1f} '
        f'C {cx - 118:.1f} {cy - 78:.1f} {cx - 56:.1f} {cy - 122:.1f} {cx:.1f} {cy - 122:.1f} '
        f'C {cx + 56:.1f} {cy - 122:.1f} {cx + 118:.1f} {cy - 78:.1f} {cx + 118:.1f} {cy + 36:.1f} Z" '
        f'fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 1.2:.2f}" stroke-linejoin="round"/>'
    )
    # inner shade contour and top finial
    out.append(
        f'<path d="M {cx - 104:.1f} {cy + 28:.1f} '
        f'C {cx - 100:.1f} {cy - 68:.1f} {cx - 46:.1f} {cy - 108:.1f} {cx:.1f} {cy - 108:.1f}" '
        f'fill="none" stroke="{_HAIR}" stroke-width="0.6"/>'
    )
    out.append(f'<rect x="{cx - 16:.1f}" y="{cy - 134:.1f}" width="32" height="12" rx="4" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    # diffuser ellipse & bulb
    out.append(f'<ellipse cx="{cx:.1f}" cy="{cy + 36:.1f}" rx="118" ry="14" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<ellipse cx="{cx:.1f}" cy="{cy + 36:.1f}" rx="96" ry="9" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    out.append(f'<path d="M {cx - 22:.1f} {cy + 40:.1f} A 22 22 0 0 0 {cx + 22:.1f} {cy + 40:.1f}" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    # slender stem
    out.append(f'<rect x="{cx - 7:.1f}" y="{cy + 62:.1f}" width="14" height="196" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<line x1="{cx - 2:.1f}" y1="{cy + 70:.1f}" x2="{cx - 2:.1f}" y2="{cy + 250:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>')
    # weighted base
    bx, by, bw, bh = cx - 88.0, cy + 258.0, 176.0, 34.0
    out.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="10" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<line x1="{bx + 10:.1f}" y1="{by + bh - 6:.1f}" x2="{bx + bw - 10:.1f}" y2="{by + bh - 6:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>')
    for j, dx in enumerate((-28, 0, 28)):
        fill = _INK if j == 1 else _PAPER
        out.append(f'<circle cx="{cx + dx:.1f}" cy="{by + bh / 2:.1f}" r="5.5" fill="{fill}" stroke="{_INK}" stroke-width="0.9"/>')
    out.extend(_dim_bar(bx, bx + bw, by + bh + 8, by + bh + 40))
    return "\n".join(out)


def _mouse_svg() -> str:
    cx, cy, r, sw = 300.0, 345.0, 155.0, 1.15
    out = _construction_circle(cx, cy, r, yb=595.0)
    # cable stub at top
    out.append(f'<path d="M {cx:.1f} {cy - 172:.1f} L {cx:.1f} {cy - 226:.1f}" fill="none" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<rect x="{cx - 9:.1f}" y="{cy - 186:.1f}" width="18" height="18" rx="3" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    # ergonomic shell outline
    out.append(
        f'<path d="M {cx:.1f} {cy - 168:.1f} '
        f'C {cx + 76:.1f} {cy - 168:.1f} {cx + 104:.1f} {cy - 102:.1f} {cx + 102:.1f} {cy - 16:.1f} '
        f'C {cx + 100:.1f} {cy + 78:.1f} {cx + 82:.1f} {cy + 166:.1f} {cx:.1f} {cy + 166:.1f} '
        f'C {cx - 82:.1f} {cy + 166:.1f} {cx - 100:.1f} {cy + 78:.1f} {cx - 102:.1f} {cy - 16:.1f} '
        f'C {cx - 104:.1f} {cy - 102:.1f} {cx - 76:.1f} {cy - 168:.1f} {cx:.1f} {cy - 168:.1f} Z" '
        f'fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}"/>'
    )
    # inner contour hairline
    out.append(
        f'<path d="M {cx:.1f} {cy - 156:.1f} '
        f'C {cx + 66:.1f} {cy - 156:.1f} {cx + 91:.1f} {cy - 96:.1f} {cx + 89:.1f} {cy - 16:.1f} '
        f'C {cx + 87:.1f} {cy + 70:.1f} {cx + 72:.1f} {cy + 153:.1f} {cx:.1f} {cy + 153:.1f} '
        f'C {cx - 72:.1f} {cy + 153:.1f} {cx - 87:.1f} {cy + 70:.1f} {cx - 89:.1f} {cy - 16:.1f} '
        f'C {cx - 91:.1f} {cy - 96:.1f} {cx - 66:.1f} {cy - 156:.1f} {cx:.1f} {cy - 156:.1f} Z" '
        f'fill="none" stroke="{_HAIR}" stroke-width="0.6"/>'
    )
    # button seam and split line
    out.append(f'<path d="M {cx - 98:.1f} {cy - 44:.1f} Q {cx:.1f} {cy - 28:.1f} {cx + 98:.1f} {cy - 44:.1f}" fill="none" stroke="{_INK}" stroke-width="{sw * 0.85:.2f}"/>')
    out.append(f'<line x1="{cx:.1f}" y1="{cy - 168:.1f}" x2="{cx:.1f}" y2="{cy - 36:.1f}" stroke="{_INK}" stroke-width="{sw * 0.85:.2f}"/>')
    # scroll wheel
    out.append(f'<rect x="{cx - 12:.1f}" y="{cy - 134:.1f}" width="24" height="58" rx="12" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    for dy in (-120, -110, -100, -90):
        out.append(f'<line x1="{cx - 7:.1f}" y1="{cy + dy:.1f}" x2="{cx + 7:.1f}" y2="{cy + dy:.1f}" stroke="{_HAIR}" stroke-width="0.7"/>')
    # DPI indicator button
    out.append(f'<rect x="{cx - 5:.1f}" y="{cy - 62:.1f}" width="10" height="16" rx="5" fill="{_INK}"/>')
    # side thumb buttons (left)
    out.append(f'<rect x="{cx - 107:.1f}" y="{cy - 20:.1f}" width="6" height="34" rx="3" fill="{_PAPER}" stroke="{_INK}" stroke-width="0.95"/>')
    out.append(f'<rect x="{cx - 107:.1f}" y="{cy + 22:.1f}" width="6" height="34" rx="3" fill="{_PAPER}" stroke="{_INK}" stroke-width="0.95"/>')
    out.extend(_dim_bar(cx - 102, cx + 102, cy + 178, cy + 210))
    return "\n".join(out)


def _lcd_svg() -> str:
    cx, cy, r, sw = 300.0, 315.0, 148.0, 1.15
    out = _construction_circle(cx, cy, r, yb=585.0)
    # outer display housing
    w, h = 276.0, 196.0
    x, y = cx - w / 2, cy - h / 2
    out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="14" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}"/>')
    # inner bezel and active panel
    out.append(f'<rect x="{x + 12:.1f}" y="{y + 12:.1f}" width="{w - 24:.1f}" height="{h - 24:.1f}" rx="6" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 0.8:.2f}"/>')
    out.append(f'<rect x="{x + 20:.1f}" y="{y + 20:.1f}" width="{w - 40:.1f}" height="{h - 40:.1f}" rx="3" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    # drafting registration marks inside the panel
    px1, py1, px2, py2 = x + 20, y + 20, x + w - 20, y + h - 20
    out.append(f'<line x1="{px1:.1f}" y1="{py1:.1f}" x2="{px2:.1f}" y2="{py2:.1f}" stroke="{_FAINT}" stroke-width="0.6"/>')
    out.append(f'<line x1="{px2:.1f}" y1="{py1:.1f}" x2="{px1:.1f}" y2="{py2:.1f}" stroke="{_FAINT}" stroke-width="0.6"/>')
    out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="42" fill="{_PAPER}" stroke="{_HAIR}" stroke-width="0.7"/>')
    out.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3.5" fill="{_INK}"/>')
    # stand neck and foot
    out.append(f'<rect x="{cx - 16:.1f}" y="{y + h:.1f}" width="32" height="58" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<line x1="{cx - 6:.1f}" y1="{y + h + 8:.1f}" x2="{cx - 6:.1f}" y2="{y + h + 50:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>')
    bx, by, bw, bh = cx - 94.0, y + h + 58.0, 188.0, 22.0
    out.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="7" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.extend(_dim_bar(x, x + w, by + bh + 12, by + bh + 44))
    return "\n".join(out)


def _generic_svg() -> str:
    cx, cy, r, sw = 300.0, 325.0, 145.0, 1.15
    out = _construction_circle(cx, cy, r, yb=585.0)
    # USB connector plug at top
    pw, ph = 64.0, 56.0
    px, py = cx - pw / 2, cy - 168.0
    out.append(f'<rect x="{px:.1f}" y="{py:.1f}" width="{pw:.1f}" height="{ph:.1f}" rx="4" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<rect x="{px + 12:.1f}" y="{py + 14:.1f}" width="14" height="16" rx="1.5" fill="none" stroke="{_INK}" stroke-width="0.9"/>')
    out.append(f'<rect x="{px + pw - 26:.1f}" y="{py + 14:.1f}" width="14" height="16" rx="1.5" fill="none" stroke="{_INK}" stroke-width="0.9"/>')
    out.append(f'<line x1="{px + 6:.1f}" y1="{py + ph - 10:.1f}" x2="{px + pw - 6:.1f}" y2="{py + ph - 10:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>')
    # main device enclosure
    bw, bh = 196.0, 224.0
    bx, by = cx - bw / 2, cy - 112.0
    out.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="16" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}"/>')
    out.append(f'<rect x="{bx + 12:.1f}" y="{by + 12:.1f}" width="{bw - 24:.1f}" height="{bh - 24:.1f}" rx="9" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    # subtle center emblem / dial ring
    out.append(f'<circle cx="{cx:.1f}" cy="{cy - 8:.1f}" r="42" fill="none" stroke="{_INK}" stroke-width="{sw * 0.9:.2f}"/>')
    out.append(f'<circle cx="{cx:.1f}" cy="{cy - 8:.1f}" r="28" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    out.append(f'<circle cx="{cx:.1f}" cy="{cy - 8:.1f}" r="4" fill="{_INK}"/>')
    # three status dots at bottom of enclosure
    for j, dx in enumerate((-28, 0, 28)):
        fill = _INK if j == 2 else _PAPER
        out.append(f'<circle cx="{cx + dx:.1f}" cy="{by + bh - 34:.1f}" r="5.5" fill="{fill}" stroke="{_INK}" stroke-width="0.9"/>')
    out.extend(_dim_bar(bx, bx + bw, by + bh + 12, by + bh + 44))
    return "\n".join(out)


def _headset_svg() -> str:
    cx, cy, r, sw = 300.0, 330.0, 150.0, 1.15
    out = _construction_circle(cx, cy, r, yb=590.0)
    # headband: outer and inner arcs
    out.append(f'<path d="M {cx - 150:.1f} {cy + 10:.1f} C {cx - 150:.1f} {cy - 150:.1f} {cx - 92:.1f} {cy - 196:.1f} {cx:.1f} {cy - 196:.1f} C {cx + 92:.1f} {cy - 196:.1f} {cx + 150:.1f} {cy - 150:.1f} {cx + 150:.1f} {cy + 10:.1f}" fill="none" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}" stroke-linecap="round"/>')
    out.append(f'<path d="M {cx - 136:.1f} {cy + 6:.1f} C {cx - 136:.1f} {cy - 140:.1f} {cx - 84:.1f} {cy - 182:.1f} {cx:.1f} {cy - 182:.1f} C {cx + 84:.1f} {cy - 182:.1f} {cx + 136:.1f} {cy - 140:.1f} {cx + 136:.1f} {cy + 6:.1f}" fill="none" stroke="{_INK}" stroke-width="{sw * 0.8:.2f}" stroke-linecap="round"/>')
    # cushion hairline along the underside of the band
    out.append(f'<path d="M {cx - 118:.1f} {cy - 20:.1f} C {cx - 112:.1f} {cy - 128:.1f} {cx - 72:.1f} {cy - 166:.1f} {cx:.1f} {cy - 166:.1f} C {cx + 72:.1f} {cy - 166:.1f} {cx + 112:.1f} {cy - 128:.1f} {cx + 118:.1f} {cy - 20:.1f}" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    for side in (-1, 1):
        ex = cx + side * 150.0
        # slider
        out.append(f'<rect x="{ex - 9:.1f}" y="{cy - 26:.1f}" width="18" height="52" rx="5" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
        out.append(f'<line x1="{ex - 4:.1f}" y1="{cy - 16:.1f}" x2="{ex - 4:.1f}" y2="{cy + 16:.1f}" stroke="{_HAIR}" stroke-width="0.6"/>')
        # ear cup
        out.append(f'<rect x="{ex - 40:.1f}" y="{cy + 22:.1f}" width="80" height="150" rx="38" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}"/>')
        out.append(f'<rect x="{ex - 28:.1f}" y="{cy + 36:.1f}" width="56" height="122" rx="28" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
        out.append(f'<circle cx="{ex:.1f}" cy="{cy + 97:.1f}" r="14" fill="none" stroke="{_INK}" stroke-width="{sw * 0.8:.2f}"/>')
        out.append(f'<circle cx="{ex:.1f}" cy="{cy + 97:.1f}" r="3" fill="{_INK}"/>')
    # microphone boom from the left cup
    out.append(f'<path d="M {cx - 168:.1f} {cy + 150:.1f} C {cx - 150:.1f} {cy + 196:.1f} {cx - 110:.1f} {cy + 214:.1f} {cx - 62:.1f} {cy + 214:.1f}" fill="none" stroke="{_INK}" stroke-width="{sw:.2f}" stroke-linecap="round"/>')
    out.append(f'<rect x="{cx - 62:.1f}" y="{cy + 206:.1f}" width="30" height="16" rx="8" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.extend(_dim_bar(cx - 190, cx + 190, cy + 236, cy + 262))
    return "\n".join(out)


def _psu_svg() -> str:
    cx, cy, r, sw = 300.0, 320.0, 150.0, 1.15
    out = _construction_circle(cx, cy, r, yb=590.0)
    # enclosure, slight isometric top edge for a box
    w, h = 290.0, 210.0
    x, y = cx - w / 2, cy - h / 2 + 10
    out.append(f'<path d="M {x:.1f} {y:.1f} L {x + 26:.1f} {y - 26:.1f} L {x + w + 26:.1f} {y - 26:.1f} L {x + w:.1f} {y:.1f} Z" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}" stroke-linejoin="round"/>')
    out.append(f'<path d="M {x + w:.1f} {y:.1f} L {x + w + 26:.1f} {y - 26:.1f} L {x + w + 26:.1f} {y + h - 26:.1f} L {x + w:.1f} {y + h:.1f} Z" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}" stroke-linejoin="round"/>')
    out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="4" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}"/>')
    # fan grille on the front face
    fx, fy, fr = cx - 48.0, cy + 10.0, 78.0
    out.append(f'<circle cx="{fx:.1f}" cy="{fy:.1f}" r="{fr:.1f}" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    for rr in (66.0, 54.0, 42.0, 30.0, 18.0):
        out.append(f'<circle cx="{fx:.1f}" cy="{fy:.1f}" r="{rr:.1f}" fill="none" stroke="{_HAIR}" stroke-width="0.7"/>')
    for i in range(8):
        a = math.radians(i * 45 + 12)
        out.append(f'<line x1="{fx + 12 * math.cos(a):.1f}" y1="{fy + 12 * math.sin(a):.1f}" x2="{fx + fr * math.cos(a):.1f}" y2="{fy + fr * math.sin(a):.1f}" stroke="{_HAIR}" stroke-width="0.7"/>')
    out.append(f'<circle cx="{fx:.1f}" cy="{fy:.1f}" r="11" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 0.9:.2f}"/>')
    out.append(f'<circle cx="{fx:.1f}" cy="{fy:.1f}" r="3" fill="{_INK}"/>')
    # side panel: power switch and USB port
    sx = cx + 112.0
    out.append(f'<rect x="{sx - 16:.1f}" y="{cy - 52:.1f}" width="32" height="44" rx="3" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<line x1="{sx:.1f}" y1="{cy - 44:.1f}" x2="{sx:.1f}" y2="{cy - 30:.1f}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<circle cx="{sx:.1f}" cy="{cy - 16:.1f}" r="4" fill="{_INK}"/>')
    out.append(f'<rect x="{sx - 20:.1f}" y="{cy + 34:.1f}" width="40" height="18" rx="2" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<line x1="{sx - 12:.1f}" y1="{cy + 43:.1f}" x2="{sx + 12:.1f}" y2="{cy + 43:.1f}" stroke="{_HAIR}" stroke-width="0.8"/>')
    # USB cable leaving the port
    out.append(f'<path d="M {sx + 20:.1f} {cy + 43:.1f} C {sx + 60:.1f} {cy + 43:.1f} {sx + 52:.1f} {cy + 110:.1f} {sx + 96:.1f} {cy + 118:.1f}" fill="none" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.extend(_dim_bar(x, x + w, y + h + 14, y + h + 46))
    return "\n".join(out)


def _keypad_svg() -> str:
    cx, cy, r, sw = 300.0, 330.0, 150.0, 1.15
    out = _construction_circle(cx, cy, r, yb=590.0)
    # cable at the top
    out.append(f'<path d="M {cx:.1f} {cy - 150:.1f} L {cx:.1f} {cy - 206:.1f}" fill="none" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<rect x="{cx - 10:.1f}" y="{cy - 164:.1f}" width="20" height="18" rx="3" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    # body
    w, h = 300.0, 250.0
    x, y = cx - w / 2, cy - 146.0
    out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="18" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw * 1.25:.2f}"/>')
    out.append(f'<rect x="{x + 12:.1f}" y="{y + 12:.1f}" width="{w - 24:.1f}" height="{h - 24:.1f}" rx="10" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    # rotary knob, top center
    kx, ky = cx, y + 62.0
    out.append(f'<circle cx="{kx:.1f}" cy="{ky:.1f}" r="34" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
    out.append(f'<circle cx="{kx:.1f}" cy="{ky:.1f}" r="26" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
    for i in range(12):
        a = math.radians(i * 30)
        out.append(f'<line x1="{kx + 36 * math.cos(a):.1f}" y1="{ky + 36 * math.sin(a):.1f}" x2="{kx + 41 * math.cos(a):.1f}" y2="{ky + 41 * math.sin(a):.1f}" stroke="{_HAIR}" stroke-width="0.7"/>')
    out.append(f'<line x1="{kx:.1f}" y1="{ky - 8:.1f}" x2="{kx:.1f}" y2="{ky - 24:.1f}" stroke="{_INK}" stroke-width="{sw * 1.2:.2f}" stroke-linecap="round"/>')
    out.append(f'<circle cx="{kx:.1f}" cy="{ky:.1f}" r="3" fill="{_INK}"/>')
    # three keys in a row
    kw, kh, gap = 72.0, 72.0, 18.0
    total = 3 * kw + 2 * gap
    ky0 = y + 140.0
    for i in range(3):
        kxx = cx - total / 2 + i * (kw + gap)
        out.append(f'<rect x="{kxx:.1f}" y="{ky0:.1f}" width="{kw:.1f}" height="{kh:.1f}" rx="9" fill="{_PAPER}" stroke="{_INK}" stroke-width="{sw:.2f}"/>')
        out.append(f'<rect x="{kxx + 8:.1f}" y="{ky0 + 8:.1f}" width="{kw - 16:.1f}" height="{kh - 16:.1f}" rx="5" fill="none" stroke="{_HAIR}" stroke-width="0.6"/>')
        if i == 1:
            out.append(f'<circle cx="{kxx + kw / 2:.1f}" cy="{ky0 + kh / 2:.1f}" r="4" fill="{_INK}"/>')
    out.extend(_dim_bar(x, x + w, y + h + 14, y + h + 46))
    return "\n".join(out)


_RENDERERS = {
    "fan": _fan_svg,
    "lamp": _lamp_svg,
    "mouse": _mouse_svg,
    "headset": _headset_svg,
    "lcd": _lcd_svg,
    "psu": _psu_svg,
    "keypad": _keypad_svg,
    "generic": _generic_svg,
}


def render_diagram(device_type: str = "generic") -> str:
    """Return a standalone inline SVG technical drawing for the given device type."""
    fn = _RENDERERS.get(device_type, _generic_svg)
    body = fn()
    return (
        '<svg class="diagram-svg" viewBox="0 0 600 660" '
        'xmlns="http://www.w3.org/2000/svg" role="img" aria-hidden="true">\n'
        + body
        + "\n</svg>"
    )


def detect_device_type(
    filename: str = "",
    command_names: Iterable[str] = (),
    *,
    device_name: str = "",
    has_streams: bool = False,
) -> str:
    """Pick the closest drafting template from filename, device name, commands, or streams."""
    if has_streams:
        return "lcd"
    haystack = " ".join([filename or "", device_name or "", *command_names]).lower()

    def has(*keys: str) -> bool:
        return any(k in haystack for k in keys)

    if has("keypad", "macro pad", "macropad", "sayo", "o3c"):
        return "keypad"
    if has("psu", "power supply", "hx1200", "epsu"):
        return "psu"
    if has("headset", "headphone", "arctis", "sidetone", "inactive time", "voice prompt",
           "mic volume", "chatmix", "inzone", "hyperx", "roccat", "sennheiser", "gsp"):
        return "headset"
    if has("lcd", "screen", "display", "oled", "tft", "ryujin", "turing", "thermalright", "ga2", "lc3"):
        return "lcd"
    if has("mouse", "dpi", "rival", "aerox", "redragon", "attack", "shark", "debounce", "lod", "polling"):
        return "mouse"
    if has("fan", "rpm", "pwm", "cooler", "pump", "quadro", "octo", "commander", "h110i"):
        return "fan"
    if has("lamp", "light", "led", "rgb", "aura", "brightness", "color", "hue", "farbwerk", "strip"):
        return "lamp"
    return "generic"
