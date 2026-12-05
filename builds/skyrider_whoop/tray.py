#!/usr/bin/env python3
"""21700 battery tray/cradle (holds one cell, ⌀21.25 x 70.5 mm).

Half-pipe cradle + flat base with strap slots and end stops (lead notch). The
base is left flat/solid for now — the drone-mount interface (holes/clip) gets
added once that dimension is known.

Usage:  python3 tray.py     # writes tray.stl
Needs:  pip install manifold3d numpy
"""
import os, struct, numpy as np
from manifold3d import Manifold

# -- cell (measured) --
CELL_DIA = 21.25
CELL_LEN = 70.5

# -- design --
RADIAL_CLEAR = 0.6          # fit clearance on diameter
WALL         = 2.2          # cradle wall
BASE_TH      = 2.6          # base plate thickness
STRAP_W      = 9.0          # strap slot length (along cell axis)
STRAP_SLOT   = 3.2          # strap slot width
END_WALL     = 1.8          # end-stop thickness
NOTCH_W      = 10.0         # lead/contact notch in the end stops

# -- drone mount: rectangular flat pattern (cell runs N-S, along the 57) --
MOUNT_NS     = 57.0         # hole spacing north-south (along cell axis / X)
MOUNT_EW     = 53.0         # hole spacing east-west (across / Y)
MOUNT_HOLE   = 2.2          # <-- PLACEHOLDER: mount screw clearance (confirm size)
MOUNT_MARGIN = 6.0          # material around the outer holes

ID = CELL_DIA + RADIAL_CLEAR
OD = ID + 2*WALL
BASE_NS = max(CELL_LEN + 2*END_WALL + 2, MOUNT_NS + 2*MOUNT_MARGIN)
BASE_EW = MOUNT_EW + 2*MOUNT_MARGIN
Z = BASE_TH + ID/2.0        # cell-axis height
SEG = 96


def box(x, y, z, cx=0.0, cy=0.0, cz=0.0):
    return Manifold.cube([x, y, z], True).translate([cx, cy, cz + z/2.0])

def xcyl(length, d, seg=SEG):
    # cylinder along X, centred at origin
    return Manifold.cylinder(length, d/2.0, d/2.0, seg, True).rotate([0, 90, 0])


def build():
    # base plate (sized to the 57 x 53 mount pattern)
    body = box(BASE_NS, BASE_EW, BASE_TH, 0, 0, 0)
    # cradle (solid), then hollow the cell cavity, then open the top
    body = body + xcyl(CELL_LEN, OD).translate([0, 0, Z])
    body = body - xcyl(CELL_LEN + 2, ID).translate([0, 0, Z])
    body = body - box(CELL_LEN + 2, OD + 2, OD, 0, 0, Z)     # remove everything above the axis

    # strap slots (two straps, a slot each side of the cradle)
    for sx in (-CELL_LEN*0.28, CELL_LEN*0.28):
        for sy in (-(OD/2 + 5), (OD/2 + 5)):
            body = body - box(STRAP_W, STRAP_SLOT, BASE_TH + 2, sx, sy, -0.5)

    # end stops with a lead/contact notch
    wall_h = Z + ID*0.18
    for ex in (-(CELL_LEN/2 + END_WALL/2), (CELL_LEN/2 + END_WALL/2)):
        w = box(END_WALL, OD, wall_h, ex, 0, 0)
        w = w - box(END_WALL + 1, NOTCH_W, wall_h, ex, 0, Z)   # notch from axis up
        body = body + w

    # --- DRONE MOUNT: 4 holes at the corners of the 57 x 53 rectangle ---
    for mx in (-MOUNT_NS/2, MOUNT_NS/2):
        for my in (-MOUNT_EW/2, MOUNT_EW/2):
            hole = Manifold.cylinder(BASE_TH + 2, MOUNT_HOLE/2, MOUNT_HOLE/2, 24, True)
            body = body - hole.translate([mx, my, BASE_TH/2])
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
    out = os.path.join(os.path.dirname(__file__), "tray.stl")
    m = build()
    n = write_stl(m, out)
    print(f"tris={n}  bbox={m.bounding_box()}")
    print(f"wrote {out}")
