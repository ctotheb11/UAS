"""UAS keyboard cockpit — main loop.

Run from the repo root:   python -m cockpit
A window opens (it must have focus to capture keys). Fly looking at the HUD.

Keys (remap in config/keymap.yaml):
  WASD   throttle(W/S) + yaw(A/D)       arrows  pitch + roll
  Space  arm toggle   Backspace disarm  X  throttle cut
  1/2/3  flight mode  F1/F2 band(ELRS)  Tab aircraft   Esc quit
"""

from __future__ import annotations
import sys
import time
import pygame

from .model import load_models, load_keymap
from .inputengine import InputEngine
from .backends import make_backend
from . import hud

LOOP_HZ = 120


def _keyset(keymap: dict) -> dict:
    """Map pygame key codes -> action names."""
    out = {}
    for action, keyname in keymap.items():
        code = pygame.key.key_code(str(keyname))
        out[code] = action
    return out


def _open_backend(model, flash_cb):
    be = make_backend(model.backend, **model.backend_opts)
    try:
        be.connect()
    except Exception as e:
        flash_cb(f"backend '{model.backend}' error: {e}")
    return be


def main():
    models, order, active = load_models()
    keymap = load_keymap()

    pygame.init()
    screen = pygame.display.set_mode((760, 420))
    pygame.display.set_caption("UAS Cockpit")
    clock = pygame.time.Clock()

    code2action = _keyset(keymap)
    held_actions: set[str] = set()

    flash_msg = ""
    flash_until = 0.0

    def flash(msg: str):
        nonlocal flash_msg, flash_until
        flash_msg = msg
        flash_until = time.time() + 2.5

    mi = order.index(active)
    model = models[order[mi]]
    eng = InputEngine(model)
    backend = _open_backend(model, flash)
    flash(f"loaded {model.name}")

    running = True
    last = time.perf_counter()
    while running:
        now = time.perf_counter()
        dt = now - last
        last = now

        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type == pygame.KEYDOWN:
                action = code2action.get(ev.key)
                if not action:
                    continue
                # discrete (edge) actions
                if action == "quit":
                    running = False
                elif action == "arm_toggle":
                    flash(eng.toggle_arm())
                elif action == "disarm":
                    eng.disarm(); flash("disarmed")
                elif action == "throttle_cut":
                    eng.throttle_cut(); flash("throttle cut")
                elif action in ("mode_1", "mode_2", "mode_3"):
                    eng.set_mode(int(action[-1]))
                elif action == "band_24":
                    backend.set_band(0); flash("band 2.4 GHz")
                elif action == "band_900":
                    backend.set_band(1); flash("band 900 MHz")
                elif action == "model_next":
                    eng.disarm()
                    backend.close()
                    mi = (mi + 1) % len(order)
                    model = models[order[mi]]
                    eng.set_model(model); eng.armed = False
                    backend = _open_backend(model, flash)
                    flash(f"aircraft: {model.name}")
                else:
                    held_actions.add(action)   # momentary / throttle
            elif ev.type == pygame.KEYUP:
                action = code2action.get(ev.key)
                if action:
                    held_actions.discard(action)

        eng.update(dt, held_actions)
        ch = eng.channels_us()
        ok = backend.send(ch, eng.armed)
        telem = backend.read_telemetry()

        status = backend.status + ("" if ok else "  [SEND FAIL]")
        if time.time() > flash_until:
            flash_msg = ""
        hud.draw(screen, eng, model, telem, status, flash_msg)
        clock.tick(LOOP_HZ)

    try:
        backend.close()
    except Exception:
        pass
    pygame.quit()
    sys.exit(0)


if __name__ == "__main__":
    main()
