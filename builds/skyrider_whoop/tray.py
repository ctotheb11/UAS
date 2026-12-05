#!/usr/bin/env python3
"""21700 battery tray/cradle (holds one cell, ⌀21.25 x 70.5 mm).

Half-pipe cradle + flat base with strap slots and end stops (lead notch), on a
57 (N-S) x 53 (E-W) 4-hole mount. Builds both cell orientations:

    python3 tray.py        # writes tray_ns.stl AND tray_ew.stl
Needs: pip install manifold3d numpy
"""
import os, struct, numpy as np
from manifold3d import Manifold

# -- cell (measured) --
CELL_DIA = 21.25
CELL_LEN = 70.5

# -- design --
RADIAL_CLEAR = 0.6
WALL         = 2.2
BASE_TH      = 2.6
STRAP_W      = 9.0
STRAP_SLOT   = 3.2
END_WALL     = 1.8
NOTCH_W      = 10.0

# -- drone mount: rectangular flat pattern --
MOUNT_NS     = 57.0        # hole spacing north-south
MOUNT_EW     = 53.0        # hole spacing east-west
MOUNT_HOLE   = 1.1         # clearance for a 1 mm mount screw
MOUNT_MARGIN = 6.0

ID = CELL_DIA + RADIAL_CLEAR
OD = ID + 2*WALL
Z = BASE_TH + ID/2.0
SEG = 96


def box(x, y, z, cx=0.0, cy=0.0, cz=0.0):
    return Manifold.cube([x, y, z], True).translate([cx, cy, cz + z/2.0])

def xcyl(length, d, seg=SEG):
    return Manifold.cylinder(length, d/2.0, d/2.0, seg, True).rotate([0, 90, 0])


def cradle_and_ends():
    # cell along X, sitting on the base; cavity hollowed, top opened, end stops
    cr = xcyl(CELL_LEN, OD).translate([0, 0, Z])
    cr = cr - xcyl(CELL_LEN + 2, ID).translate([0, 0, Z])
    cr = cr - box(CELL_LEN + 2, OD + 2, OD, 0, 0, Z)
    wall_h = Z + ID*0.18
    for ex in (-(CELL_LEN/2 + END_WALL/2), (CELL_LEN/2 + END_WALL/2)):
        w = box(END_WALL, OD, wall_h, ex, 0, 0)
        w = w - box(END_WALL + 1, NOTCH_W, wall_h, ex, 0, Z)
        cr = cr + w
    return cr

def strap_cutters():
    s = None
    for sx in (-CELL_LEN*0.28, CELL_LEN*0.28):
        for sy in (-(OD/2 + 5), (OD/2 + 5)):
            b = box(STRAP_W, STRAP_SLOT, BASE_TH + 2, sx, sy, -0.5)
            s = b if s is None else s + b
    return s


def build(orient):
    cr = cradle_and_ends()
    sl = strap_cutters()
    if orient == "EW":
        cr = cr.rotate([0, 0, 90])
        sl = sl.rotate([0, 0, 90])

    half_long = CELL_LEN/2 + END_WALL + 2
    half_cross = OD/2 + 6
    cell_hx, cell_hy = (half_long, half_cross) if orient == "NS" else (half_cross, half_long)
    bx = 2*max(cell_hx, MOUNT_EW/2 + MOUNT_MARGIN)
    by = 2*max(cell_hy, MOUNT_NS/2 + MOUNT_MARGIN)

    body = box(bx, by, BASE_TH) + cr - sl
    # screw holes in a N-E-S-W diamond: N/S = 57 apart (on Y), E/W = 53 apart (on X)
    holes = [(0,  MOUNT_NS/2),   # N
             (0, -MOUNT_NS/2),   # S
             ( MOUNT_EW/2, 0),   # E
             (-MOUNT_EW/2, 0)]   # W
    for (mx, my) in holes:
        body = body - Manifold.cylinder(BASE_TH + 2, MOUNT_HOLE/2, MOUNT_HOLE/2, 20, True).translate([mx, my, BASE_TH/2])
    return body


def write_stl(manifold, path):
    mesh = manifold.to_mesh()
    vp = np.asarray(mesh.vert_properties, dtype=np.float32)
    nprop = mesh.num_prop if hasattr(mesh, "num_prop") else vp.shape[-1]
    vp = vp.reshape(-1, nprop)
    verts = vp[:, :3]
    tris = np.asarray(mesh.tri_verts, dtype=np.int64).reshape(-1, 3)
    tv = verts[tris]
    with open(path, "wb") as f:
        f.write(b"\0"*80); f.write(struct.pack("<I", len(tris)))
        for t in tv:
            n = np.cross(t[1]-t[0], t[2]-t[0]); ln = np.linalg.norm(n)
            n = n/ln if ln > 0 else n
            f.write(struct.pack("<12fH", *n, *t[0], *t[1], *t[2], 0))
    return len(tris)


if __name__ == "__main__":
    here = os.path.dirname(__file__)
    for orient in ("NS", "EW"):
        m = build(orient)
        out = os.path.join(here, f"tray_{orient.lower()}.stl")
        n = write_stl(m, out)
        print(f"{orient}: tris={n} bbox={m.bounding_box()} -> {out}")
