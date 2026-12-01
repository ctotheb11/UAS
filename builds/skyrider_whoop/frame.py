#!/usr/bin/env python3
"""Sky Rider cinewhoop frame (Air75-style) — parametric, for the F33 board,
the stock geared motor pods and 122 mm props, with a top-mounted 21700.

First pass / massing. Locked dims come from measured parts; a few motor-seat
dims are placeholders (marked) to firm up after a test-fit.

Usage:  python3 frame.py            # writes frame.stl (DUCT_STYLE below)
        DUCT_STYLE=A python3 frame.py
Needs:  pip install manifold3d numpy
"""
import os, struct, numpy as np
from manifold3d import Manifold

# ---------------- parameters (mm) ----------------
DUCT_STYLE   = os.environ.get("DUCT_STYLE", "B")   # A full duct, B thin ring, C open

# -- locked (measured) --
PROP_DIA     = 122.0
BOARD        = 27.0
HOLE_X       = 19.5      # board hole spacing (horizontal)
HOLE_Y       = 16.5      # board hole spacing (vertical)
HOLE_PILOT   = 1.3       # pilot for 1.5 mm self-tappers
GEAR_OD      = 24.54     # big prop gear
MOTOR_OD     = 11.25     # motor body
POD_LEN      = 29.92     # gear top -> motor bottom (centres ~12.0 apart)
POD_H        = 39.0      # prop-shaft top -> base bottom
FLANGE_TH    = 2.82      # base flange thickness

# -- design choices --
TIP_CLEAR    = 1.5       # prop tip -> duct inner wall
DUCT_WALL    = 1.2       # thin visual ring = ~3 perimeters at 0.4 mm (not crash structure)
MOTOR_SPACING= 128.0     # adjacent motor centre-to-centre (ducts just clear)
DECK_TH      = 3.0
ARM_W        = 7.0
RING_H       = {"A": 20.0, "B": 9.0, "C": 0.0}[DUCT_STYLE]
SPOKES       = 2         # struts holding each motor seat inside its ring

# -- motor seat (flange = obround: ⌀24.54 gear end, ⌀11.25 motor end, 29.92 long) --
SEAT_WALL    = 2.6       # wall around the flange pocket
SEAT_FLOOR   = 2.4       # floor under the flange
FLANGE_SLOP  = 0.25      # press-fit clearance added to the pocket
CENTER_HUB   = 9.0       # clearance under the gear for the output hub/shaft
MOTOR_OFFSET = POD_LEN - GEAR_OD/2 - MOTOR_OD/2   # gear centre -> motor centre (~12.0)
LATCH_W      = 7.0       # latch tab width
LATCH_LIP    = 2.0       # hook overhang (~2 mm)
SCREW_PILOT  = 0.85      # pilot for a 1 mm self-tapping retention screw

# -- central mount + battery --
STANDOFF_OD  = 4.4
STANDOFF_H   = 4.0
PLATE_TH     = 2.4
CELL_DIA     = 21.6      # 21700 + clearance
CELL_LEN     = 70.0
SADDLE_H     = 12.0      # cradle wall height
STRAP_W      = 6.0

DUCT_ID = PROP_DIA + 2*TIP_CLEAR          # 125.0
DUCT_OD = DUCT_ID + 2*DUCT_WALL           # 129.4
S = MOTOR_SPACING/2.0
CENTERS = [(S, S), (S, -S), (-S, S), (-S, -S)]

SEG = 160


def cyl(h, d, seg=64, z=0.0):
    return Manifold.cylinder(h, d/2.0, d/2.0, seg).translate([0, 0, z])

def tube(h, od, idd, seg=SEG, z=0.0):
    return (cyl(h, od, seg) - cyl(h+0.4, idd, seg, -0.2)).translate([0, 0, z])

def box(x, y, z, cx=0.0, cy=0.0, cz=0.0):
    return Manifold.cube([x, y, z], True).translate([cx, cy, cz + z/2.0])

def stadium(h, d_big, d_small, offset, seg=56, z=0.0):
    # obround prism: big circle at origin + small circle at +X, convex-hulled
    a = cyl(h, d_big, seg, z)
    b = cyl(h, d_small, max(24, seg // 2), z).translate([offset, 0, 0])
    return (a + b).hull()


def duct_ring(cx, cy):
    parts = []
    if DUCT_STYLE != "C":
        parts.append(tube(RING_H, DUCT_OD, DUCT_ID, SEG, DECK_TH).translate([cx, cy, 0]))
    else:  # open: three little tip bumpers instead of a ring
        for a in (0, 120, 240):
            rad = np.radians(a)
            bx = cx + (DUCT_OD/2-1)*np.cos(rad)
            by = cy + (DUCT_OD/2-1)*np.sin(rad)
            parts.append(cyl(8, 5, 24, DECK_TH).translate([bx, by, 0]))
    m = parts[0]
    for p in parts[1:]:
        m = m + p
    return m


def motor_seat(cx, cy):
    """Obround flange press-fits into a stadium pocket; the gear sits at the seat
    centre and the motor offsets toward frame centre; a latch hooks the gear-end
    edge and a screw drops through a flange notch on the opposite edge. Built in
    local coords (motor along +X), then rotated so +X points toward centre."""
    pad_h = FLANGE_TH + SEAT_FLOOR
    off = MOTOR_OFFSET

    # outer pad = flange stadium grown by the wall
    seat = stadium(pad_h, GEAR_OD + 2*SEAT_WALL, MOTOR_OD + 2*SEAT_WALL, off, 56, 0)
    # flange pocket (open top) = flange stadium + press-fit slop
    pocket = stadium(FLANGE_TH + 0.4, GEAR_OD + FLANGE_SLOP, MOTOR_OD + FLANGE_SLOP, off, 56, SEAT_FLOOR)
    seat = seat - pocket
    # centre clearance for the output hub/shaft under the gear
    seat = seat - cyl(pad_h + 1, CENTER_HUB, 32, -0.5)

    # latch tab at the MOTOR end (+X) with a hook lip overhanging the pocket.
    # Lip underside = flange top (pad_h) so it clamps; a 45-deg lead-in ramp lets
    # the flange cam the latch outward and snap under as it seats.
    medge = MOTOR_OFFSET + MOTOR_OD/2
    latch = box(SEAT_WALL + LATCH_LIP, LATCH_W, pad_h + 1.4, medge + SEAT_WALL/2 - LATCH_LIP/2, 0, 0)
    lip = box(LATCH_LIP + 0.6, LATCH_W, 1.2, medge - LATCH_LIP/2, 0, pad_h)
    seat = seat + latch + lip
    # lead-in ramp: bevel the lip's inner-bottom edge
    ramp = box(2.6, LATCH_W + 2, 2.6, 0, 0, 0).rotate([0, 45, 0]).translate([medge - LATCH_LIP - 0.3, 0, pad_h])
    seat = seat - ramp
    # flex relief slots either side of the latch so the arm can spring outward
    for sy in (1, -1):
        seat = seat - box(SEAT_WALL + LATCH_LIP + 1, 1.0, pad_h + 2, medge + SEAT_WALL/2, sy*(LATCH_W/2 + 0.5), -0.5)

    # screw: bare pin hole only (no boss — a boss would cover the flange), at the
    # gear end, 45 deg off the long axis, through the flange notch into the floor
    pin_ang = np.radians(135.0)   # 45 deg from the gear-end axis (mirror = 225)
    pr = GEAR_OD/2
    px, py = pr*np.cos(pin_ang), pr*np.sin(pin_ang)
    seat = seat - cyl(pad_h + 1, SCREW_PILOT, 16, -0.5).translate([px, py, 0])

    ang = np.degrees(np.arctan2(-cy, -cx))   # +X -> toward frame centre
    return seat.rotate([0, 0, ang]).translate([cx, cy, 0])


def spokes(cx, cy):
    # struts from motor seat out to the duct ring (hold the seat centred)
    m = None
    inner = (GEAR_OD + 2*SEAT_WALL)/2 + 0.5
    outer = DUCT_ID/2 + 1
    for i in range(SPOKES):
        ang = 90*i + 45
        bar = box(outer-inner, ARM_W*0.7, DECK_TH, (inner+outer)/2.0, 0, 0)
        bar = bar.rotate([0, 0, ang]).translate([cx, cy, 0])
        m = bar if m is None else m + bar
    return m


def arms():
    m = None
    for cx, cy in CENTERS:
        L = (cx**2 + cy**2) ** 0.5
        ang = np.degrees(np.arctan2(cy, cx))
        bar = box(L, ARM_W, DECK_TH, L/2.0, 0, 0).rotate([0, 0, ang])
        m = bar if m is None else m + bar
    return m


def center_hub():
    hub = cyl(DECK_TH, 40, 48, 0)
    # board standoffs on top
    for sx in (-HOLE_X/2, HOLE_X/2):
        for sy in (-HOLE_Y/2, HOLE_Y/2):
            post = cyl(STANDOFF_H, STANDOFF_OD, 24, DECK_TH).translate([sx, sy, 0])
            post = post - cyl(STANDOFF_H+1, HOLE_PILOT, 16, DECK_TH-0.5).translate([sx, sy, 0])
            hub = hub + post
    return hub


def battery_saddle():
    # two cradle walls (semicircle notch) + strap slots, cell laid along X
    z0 = DECK_TH
    wall_th = 2.4
    m = None
    for yy in (-CELL_LEN*0.30, CELL_LEN*0.30):
        w = box(CELL_DIA+2*wall_th, wall_th, SADDLE_H, 0, yy, z0)
        notch = cyl(wall_th+1, CELL_DIA, 48, 0).rotate([90, 0, 0]).translate([0, yy+wall_th/2+0.5, z0+SADDLE_H-CELL_DIA/2+3])
        w = w - notch
        m = w if m is None else m + w
    return m


def build():
    m = arms() + center_hub()
    for cx, cy in CENTERS:
        m = m + duct_ring(cx, cy) + motor_seat(cx, cy)
        if DUCT_STYLE != "C":
            m = m + spokes(cx, cy)
    m = m + battery_saddle()
    return m


def write_stl(manifold, path):
    mesh = manifold.to_mesh()
    vp = np.asarray(mesh.vert_properties, dtype=np.float32)
    nprop = mesh.num_prop if hasattr(mesh, "num_prop") else vp.shape[-1]
    vp = vp.reshape(-1, nprop)
    verts = vp[:, :3]
    tris = np.asarray(mesh.tri_verts, dtype=np.int64).reshape(-1, 3)
    tv = verts[tris]
    with open(path, "wb") as f:
        f.write(b"\0"*80)
        f.write(struct.pack("<I", len(tris)))
        for t in tv:
            n = np.cross(t[1]-t[0], t[2]-t[0])
            ln = np.linalg.norm(n)
            n = n/ln if ln > 0 else n
            f.write(struct.pack("<12fH", *n, *t[0], *t[1], *t[2], 0))
    return len(tris)


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(__file__), "frame.stl")
    if os.environ.get("SEAT_ONLY"):
        out = os.path.join(os.path.dirname(__file__), "seat.stl")
        model = motor_seat(0.0, -40.0)   # one seat, motor offset pointing "up" in view
    else:
        model = build()
    n = write_stl(model, out)
    bb = model.bounding_box()
    print(f"style={DUCT_STYLE}  tris={n}")
    print(f"bbox mm: {bb}")
    print(f"wrote {out}")
