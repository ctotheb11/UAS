# Sky Rider cinewhoop frame

A custom Air75-style ducted frame for the stripped Sky Rider: F33 board, stock
geared motor pods, 122 mm props, single **21700** on top. Flown from the UAS
cockpit over the Wi-Fi backend.

`frame.py` generates `frame.stl` parametrically (manifold3d). Duct style is a
toggle: `DUCT_STYLE=A|B|C python3 frame.py` — A full ducts, **B thin rings
(default)**, C open arms + bumpers.

## Measured parts (locked)
| Item | Value |
|---|---|
| Board | 27 × 27 mm, holes 19.5 × 16.5 mm, ⌀1.5, 1 mm thick |
| Prop | 122 mm ⌀ |
| Prop gear OD | 24.54 mm |
| Motor body OD | 11.25 mm |
| Pod length (gear+motor) | 29.92 mm (centres ~12.0 apart) |
| Pod height | 39.0 mm |
| Base flange thickness | 2.82 mm |

## Still placeholder (confirm after test-fit)
- `FLANGE_DIA` — pod base flange diameter (seat pocket)
- pod retention method — screws vs press-fit
- prop-plane height above the deck (duct vertical position)
- landing gear (to be designed)

## Print
Designed to print **flipped** (ducts on the plate, landing gear up) — PETG,
thin walls. Orientation note lives in the slicer for now.

## Status
First-pass massing. Form + board mount + duct sizing + spacing are in; motor
seat and 21700 cradle get refined once the placeholders are confirmed.
