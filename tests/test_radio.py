"""The RTL-SDR side: demodulation, RDS / ADS-B decoding, naming signals, recordings, and the app's client."""
import base64
import json
import os
import sys

import numpy as np
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [REPO, os.path.join(REPO, "rf_survey")]
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from rfsurvey import dsp, signals                               # noqa: E402

RATE, BLOCK = 2_400_000, 240_000
BINS = int(round((signals.HI - signals.LO) / signals.BIN))


def _fm(offset, tone, deviation, blocks=4):
    t = np.arange(BLOCK * blocks) / RATE
    iq = 0.4 * np.exp(1j * (2 * np.pi * offset * t - deviation / tone * np.cos(2 * np.pi * tone * t)))
    return np.clip(np.stack([iq.real, iq.imag], 1).ravel() * 127.5 + 127.5, 0, 255).astype(np.uint8)


def _tone_of(audio):
    sp = np.abs(np.fft.rfft(audio * np.hanning(len(audio))))
    return np.argmax(sp[20:]) * 1.0 + 20, len(audio)


def test_fm_audio_comes_out_at_the_right_pitch():
    for mode, dev in (("wfm", 50e3), ("nfm", 3e3)):
        raw = _fm(-250e3, 1000.0, dev)
        dem = dsp.Demod(RATE, BLOCK, mode)
        out = np.concatenate([dem(dsp.to_iq(raw[i * 2 * BLOCK:(i + 1) * 2 * BLOCK]), -250e3) for i in range(4)])[4800:]
        k, n = _tone_of(out)
        assert abs(k * dsp.AUDIO_RATE / n - 1000) < 15, mode


def test_fm_stereo_keeps_left_and_right_apart():
    n = 8
    t = np.arange(BLOCK * n) / RATE
    left, right = np.sin(2 * np.pi * 1000 * t), np.sin(2 * np.pi * 400 * t)
    th = 2 * np.pi * 19000 * t + 0.7

    def play(pilot, stereo):
        mpx = 0.45 * (left + right) + pilot * 0.45 * (left - right) * np.sin(2 * th) + pilot * 0.1 * np.sin(th)
        iq = 0.4 * np.exp(2j * np.pi * 75e3 * np.cumsum(mpx) / RATE)
        raw = np.clip(np.stack([iq.real, iq.imag], 1).ravel() * 127.5 + 127.5, 0, 255).astype(np.uint8)
        dem = dsp.Demod(RATE, BLOCK, "wfm", stereo)
        out = [dem(dsp.to_iq(raw[i * 2 * BLOCK:(i + 1) * 2 * BLOCK]), 0) for i in range(n)]
        return np.concatenate(out[3:]), dem

    def tone(x, f):
        return abs(np.mean(x * np.exp(-2j * np.pi * f * np.arange(len(x)) / dsp.AUDIO_RATE)))
    out, dem = play(1, True)
    assert dem.blend > 0.9
    assert tone(out[:, 0], 1000) > 20 * tone(out[:, 0], 400)          # left has only the left tone (26 dB)
    assert tone(out[:, 1], 400) > 20 * tone(out[:, 1], 1000)
    out, dem = play(0, True)                                        # a mono station stays mono
    assert dem.blend == 0 and np.allclose(out[:, 0], out[:, 1])
    assert play(1, False)[0].ndim == 1


def test_adsb_reference_messages():
    d = dsp.AdsbDecoder()
    d.decode(bytes.fromhex("8D40621D58C382D690C8AC2863A7"), 1.0)
    a = d.decode(bytes.fromhex("8D40621D58C386435CC412692AD6"), 1.5)
    assert a["icao"].lower() == "40621d" and a["alt_ft"] == 38000
    assert dsp.AdsbDecoder().decode(bytes.fromhex("8D4840D6202CC371C32CE0576098"), 1.0)["callsign"].strip() == "KLM1023"


def _sweep(lines):
    avg = np.random.default_rng(0).normal(-30, 0.5, BINS)
    exact = (signals.LO + (np.arange(BINS) + 0.5) * signals.BIN) / 1e6
    for mhz, width, db in lines:
        hit = np.abs(exact - mhz) <= max(width / 2, 0.051)
        avg[hit] += db
        if width < 0.1:
            exact[hit] = mhz
    return avg, avg, exact


def test_signals_are_named():
    found = signals.find_signals(*_sweep([(98.3, 0.2, 30), (162.55, 0, 25), (875, 9, 30), (128.875, 0, 20)]))
    by = {s["kind"]: s for s in found}
    assert by["fm"]["freq_mhz"] == 98.3 and by["fm"]["mode"] == "wfm"
    assert by["weather"]["freq_mhz"] == 162.55 and by["weather"]["access"] == "open"
    assert by["cell"]["access"] == "encrypted" and by["cell"]["mode"] is None
    assert by["air"]["mode"] == "am"


def test_monitor_cable_tones_are_not_called_signals():
    found = signals.find_signals(*_sweep([(49.5 * k, 0, 20) for k in (5, 6, 7, 22, 24, 26)]))
    assert found and all("HDMI" in s["what"] and s["mode"] is None for s in found)


def test_private_bands_are_never_heard_or_recorded():
    for mhz in (617, 750, 800 + 75, 891, 929.6, 1712, 1765):
        assert signals.audio_mode(mhz) is None and not signals.may_record(mhz), mhz
    assert signals.audio_mode(98.3) == "wfm" and signals.may_record(98.3)


def test_recording_lists_what_is_inside(tmp_path):
    from rfsurvey.radio import Recording
    raw = _fm(-250e3, 1000.0, 50e3, 6)
    (tmp_path / "a.cu8").write_bytes(raw.tobytes())
    (tmp_path / "a.json").write_text(json.dumps(dict(center=98.55e6, rate=RATE, freq_mhz=98.3, mode="wfm", seconds=0.6)))
    r = Recording(str(tmp_path / "a.cu8"))
    assert r.blocks == 6 and r.contents()[0]["freq_mhz"] == 98.3
    r.close()


def test_recording_runs_until_stopped(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from rfsurvey import radio
    monkeypatch.setattr(radio, "REC_DIR", tmp_path)
    monkeypatch.setattr(radio, "SPARE", 0)
    src = SimpleNamespace(center=98.55e6, rate=RATE, block=100)
    r = radio.Recorder(src, 98.3e6, "wfm", "x")
    raw, audio = np.zeros(200, np.uint8), np.zeros((4800, 2))
    assert all(r.add(raw, audio) for _ in range(1200))        # two minutes: no time limit
    r.close()
    assert json.loads(next(tmp_path.glob("*.json")).read_text())["seconds"] == 120
    monkeypatch.setattr(radio, "SPARE", 1e30)                 # a full disk ends it
    r.done = 49
    r.f, r.wav = open(tmp_path / "z", "wb"), None
    assert r.add(raw, None) is False
    r.f.close()


def test_sound_plays_at_the_right_speed(monkeypatch):
    """The output must open exactly as asked, or sound plays at the wrong speed."""
    import time
    import pygame
    from rfsurvey.radio import Speaker
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    pygame.mixer.quit()
    sp = Speaker()
    try:
        end = time.time() + 5
        while not sp.ready and time.time() < end:
            time.sleep(0.02)
        assert sp.ready and pygame.mixer.get_init() == (dsp.AUDIO_RATE, -16, 2)
        assert abs(pygame.mixer.Sound(buffer=bytes(4 * dsp.AUDIO_RATE)).get_length() - 1) < 0.01
    finally:
        sp._stop = True
        time.sleep(0.6)
        pygame.mixer.quit()


def test_any_band_can_be_chosen():
    t = np.arange(BLOCK * 6) / RATE
    for width, swing in ((40e3, 14e3), (90e3, 35e3)):              # between narrow and wide FM
        sig = 0.4 * np.exp(1j * (-swing / 1000 * np.cos(2 * np.pi * 1000 * t)))
        near = 0.4 * np.exp(2j * np.pi * (width * 0.9) * t)          # a neighbour just outside the band
        iq = sig + near
        raw = np.clip(np.stack([iq.real, iq.imag], 1).ravel() * 127.5 + 127.5, 0, 255).astype(np.uint8)
        dem = dsp.Demod(RATE, BLOCK, "nfm", width=width)
        x = np.concatenate([dem(dsp.to_iq(raw[i * 2 * BLOCK:(i + 1) * 2 * BLOCK]), 0) for i in range(6)])[9600:]
        tone = 2 * abs(np.mean(x * np.exp(-2j * np.pi * 1000 * np.arange(len(x)) / dsp.AUDIO_RATE))) ** 2
        assert tone > 0.9 * np.mean(x ** 2), width                    # nearly all of the sound is the tone


def test_a_chosen_band_never_reaches_private_frequencies():
    assert signals.may_listen(98.3, 0.23) and signals.may_listen(615, 0.1)
    assert not signals.may_listen(616.95, 0.2)                       # its top end is in the cellular band
    assert not signals.may_listen(928.05, 0.2) and not signals.may_listen(750, 0.01)


def _fake_recording(folder, stem, label):
    for e in (".cu8", ".wav"):
        (folder / (stem + e)).write_bytes(b"x")
    (folder / (stem + ".json")).write_text(json.dumps(dict(label=label, started="2026-12-15 10:00:00", freq_mhz=98.3,
                                                           seconds=5, mode="wfm")))


def test_rename_and_delete_recordings(tmp_path, monkeypatch):
    from station import radio
    monkeypatch.setattr(radio, "REC_DIR", tmp_path)
    _fake_recording(tmp_path, "a_98.300MHz", "XHPX")
    _fake_recording(tmp_path, "b", "other")
    rec = next(r for r in radio.recordings() if r["label"] == "XHPX")
    assert "already" in radio.rename_recording(rec, "b") and "name" in radio.rename_recording(rec, " ?* ")
    assert radio.rename_recording(rec, 'Ad: v1.2 "test"') == ""
    assert {p.name for p in tmp_path.glob("Ad*")} == {"Ad v1.2 test" + e for e in (".cu8", ".wav", ".json")}
    rec = next(r for r in radio.recordings() if r["label"] == "Ad v1.2 test")
    binned = []
    monkeypatch.setattr(radio, "_recycle", lambda p: (binned.append(p), os.remove(p)) and True)
    assert radio.delete_recording(rec) == "" and len(binned) == 3
    assert [r["label"] for r in radio.recordings()] == ["other"]


def test_client_turns_events_into_a_list():
    from station.radio import RadioService
    r = RadioService(autostart=None)                # no engine: feed it by hand
    avg, _, exact = _sweep([(98.3, 0.2, 30), (162.55, 0, 25)])
    for i in range(0, BINS - 20, 20):
        lo = signals.LO + i * signals.BIN
        r.feed(dict(e="row", lo=lo, db=avg[i:i + 20].tolist(), x=(exact[i:i + 20] * 1e6 - lo).tolist()), now=100.0)
    r.feed(dict(e="swept"), now=100.0)
    r.feed(dict(e="rds", mhz=98.3, info=dict(name="XHPX", text="song")), now=101.0)
    r.feed(dict(e="ism", line='{"model":"Acurite-Tower","id":7,"temperature_C":21.5,"freq":433.92}'), now=101.0)
    r.feed(dict(e="adsb", a=dict(icao="40621d", alt_ft=38000)), now=101.0)
    got = {s["kind"]: s for s in r.signals(now=102.0)}
    assert got["fm"]["name"] == "XHPX" and got["fm"]["text"] == "song"
    assert got["sensor"]["name"].startswith("Acurite-Tower") and "38,000 ft" in got["adsb"]["name"]
    r.feed(dict(e="live", freq=98.3e6, db=base64.b64encode(bytes(1024)).decode(), rate=RATE, center=98.55e6))
    assert len(r.live["spec"]) == 1024 and len(r.wf) == 1
    r.feed(dict(e="fatal", text="usb_open error -3"))
    assert "WinUSB" in r.problem


def _station(monkeypatch, tmp_path):
    import pygame
    import station.__main__ as sm
    import station.rf as rf
    from station.radio import RadioService
    from station.state import UiState
    pygame.display.init()
    pygame.font.init()
    pygame.joystick.init()
    win = pygame.display.set_mode((1280, 800))
    monkeypatch.setattr(sm, "UiState", lambda: UiState(str(tmp_path / "s.yaml")))
    monkeypatch.setattr(rf, "RadioService", lambda: RadioService(autostart=None))
    monkeypatch.setattr(rf, "candidate_ports", lambda: [])

    class Args:
        tab = None
    return sm, sm.Station(Args()), win, pygame


def test_flight_controls_only_on_fly(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    key = next(k for k, a in st.code2action.items() if a in ("arm_toggle", "arm"))
    press = pygame.event.Event(pygame.KEYDOWN, key=key, mod=0)
    try:
        assert st.tab == "rf"
        st.handle(press)
        assert not st.eng.armed
        assert not any(n in ("video", "link") for n, _, _ in st.statuses(True))
        st.draw(win, True)
        assert st.tab_rects["fly"].x > 900 and st.tab_rects["video"].right <= 1280      # on the right side
        st.set_tab("fly")
        st.handle(press)
        assert st.eng.armed
        st.set_tab("rf")                             # Backspace still disarms anywhere
        st.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_BACKSPACE, mod=0))
        assert not st.eng.armed
    finally:
        st.close()


def test_drag_selects_a_band_and_dialogs_take_the_keys(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    from station import radio
    monkeypatch.setattr(radio, "REC_DIR", tmp_path)
    _fake_recording(tmp_path, "one", "old")
    r, sent = st.rf.radio, []
    r.send, r.on = lambda **c: sent.append(c), True

    def mouse(kind, x, y=250):
        st.handle(pygame.event.Event(kind, button=1, pos=(x, y)))
    try:
        st.click_target(("signal", dict(freq_mhz=146.5, width_mhz=0.02, kind="ham", what="x", access="open", mode="nfm",
                                        name="", above_floor_db=20)))
        r.feed(dict(e="live", freq=146.5e6, db=base64.b64encode(bytes(1024)).decode(), rate=RATE, center=146.75e6, mode="nfm",
                    snr=20, open=True, loud=0.1, sound="ok", rec=None, width=12500, custom=False))
        st.draw(win, True)
        mouse(pygame.MOUSEBUTTONDOWN, 300)
        st.draw(win, True)
        assert sent[-1]["cmd"] == "listen"                           # nothing happens until release
        mouse(pygame.MOUSEBUTTONUP, 340)
        assert sent[-1]["cmd"] == "tune" and 80e3 < sent[-1]["width"] < 120e3 and sent[-1]["mode"] == "nfm"
        mouse(pygame.MOUSEBUTTONDOWN, 300)
        mouse(pygame.MOUSEBUTTONUP, 302)
        assert "width" not in sent[-1]                               # a plain click: the usual width

        st.idv.show("rec")
        st.draw(win, True)
        st.idv._dialog("rename", st.idv._recs[0])
        for ch in "new":
            st.handle(pygame.event.Event(pygame.KEYDOWN, key=ord(ch), mod=0, unicode=ch))
        st.draw(win, True)
        st.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0, unicode="\r"))
        assert st.idv.dialog is None and (tmp_path / "new.cu8").exists()
        st.draw(win, True)
        st.idv._dialog("delete", st.idv._recs[0])
        st.draw(win, True)
        st.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode=""))
        assert st.idv.dialog is None and (tmp_path / "new.cu8").exists()
    finally:
        st.close()


def test_right_drag_moves_and_wheel_zooms(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    r, sent, at = st.rf.radio, [], [(0, 0)]
    r.send, r.on = lambda **c: sent.append(c), True
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at[0])
    v = st.idv.viewer

    def live(center=149.75e6, rate=RATE, **kw):
        r.feed(dict(dict(e="live", freq=149.5e6, db=base64.b64encode(bytes(1024)).decode(), rate=rate, center=center,
                         mode="nfm", snr=20, open=True, loud=0.1, sound="ok", rec=None, width=12500, custom=False), **kw))

    def button(kind, n, x):
        at[0] = (x, 250)
        st.handle(pygame.event.Event(kind, button=n, pos=at[0]))
    try:
        st.click_target(("signal", dict(freq_mhz=149.5, width_mhz=0.02, kind="mil", what="x", access="mixed", mode="nfm",
                                        name="", above_floor_db=20)))
        live()
        st.draw(win, True)
        before, x = v.axis.mhz(400), 400
        button(pygame.MOUSEBUTTONDOWN, 3, x)
        at[0] = (100, 250)                                       # pull left: higher frequencies come in
        st.draw(win, True)
        assert abs(v.axis.mhz(100) - before) < 0.01              # what was grabbed stays under the pointer
        button(pygame.MOUSEBUTTONUP, 3, 100)
        st.draw(win, True)
        views = [c for c in sent if c["cmd"] == "view"]
        assert views and views[-1]["hi"] > 151e6 and v.pan is None

        live(center=sum(v.view) / 2 * 1e6, away=True, mode=None)
        st.draw(win, True)
        f = v.axis.mhz(500)
        at[0] = (500, 250)
        st.handle(pygame.event.Event(pygame.MOUSEWHEEL, y=3))
        st.draw(win, True)
        assert abs(v.axis.mhz(500) - f) < 0.005 and v.view[1] - v.view[0] < 1.3
        for _ in range(40):
            st.handle(pygame.event.Event(pygame.MOUSEWHEEL, y=3))
            st.draw(win, True)
        assert abs(v.view[1] - v.view[0] - 0.01) < 1e-6
        v._reset()
        live(rec=5.0)                                            # recording: can't leave the capture
        st.draw(win, True)
        cap = v._capture(r.live)
        button(pygame.MOUSEBUTTONDOWN, 3, 600)
        at[0] = (20, 250)
        st.draw(win, True)
        assert abs(v.view[1] - cap[1]) < 1e-6
    finally:
        st.close()


def test_zoomed_detail_separates_close_tones():
    from rfsurvey import radio
    t = np.arange(BLOCK) / RATE
    iq = (0.2 * np.exp(2j * np.pi * 100_000 * t) + 0.2 * np.exp(2j * np.pi * 101_500 * t)).astype(np.complex64)
    iq += np.random.default_rng(0).normal(0, 0.01, BLOCK).astype(np.float32)
    z = radio.zoomed(iq, dsp.psd(iq), 150e6, RATE, (150.09e6, 150.11e6))
    db = radio.unpack(z["db"])
    f = z["lo"] + (np.arange(len(db)) + 0.5) / len(db) * (z["hi"] - z["lo"])
    a, mid, b = (db[np.argmin(abs(f - x))] for x in (150.1, 150.10075, 150.1015))
    assert min(a, b) > mid + 15
    assert radio.zoomed(iq, dsp.psd(iq), 150e6, RATE, None) is None


def test_empty_parts_of_the_charts_can_be_opened(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    r, sent, at = st.rf.radio, [], [(0, 0)]
    r.send, r.on = lambda **c: sent.append(c), True
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at[0])
    try:
        for tab in ("rf", "identify"):                     # nothing has been heard anywhere yet
            st.idv.leave()
            st.set_tab(tab)
            st.draw(win, True)
            at[0] = (110, 220)                             # near the left end: low band
            st.draw(win, True)
            st.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=at[0]))
            assert sent[-1]["cmd"] == "listen" and 27.4e6 < sent[-1]["freq"] < 50e6 and sent[-1]["mode"] == "nfm", tab
            assert st.idv.viewing and st.tab == "identify"
            st.draw(win, True)
    finally:
        st.close()
    from station import spectrum as sp
    ax = sp.Axis(0, 1200, 24, 1766, log=True)
    sigs = [dict(signals.spot(297.0), width_mhz=0.02), dict(signals.spot(740.0), width_mhz=30.0, name="tower")]
    assert sp.pick(sigs, ax, ax.px(297.5))["freq_mhz"] == 297.0            # right on a signal
    assert abs(sp.pick(sigs, ax, ax.px(305))["freq_mhz"] - 305) < 0.01     # beside it: exactly there
    s = sp.pick(sigs, ax, ax.px(750))
    assert abs(s["freq_mhz"] - 750) < 0.01 and s["name"] == "tower"
    assert signals.spot(98.26)["freq_mhz"] == 98.3 and signals.spot(88.01)["freq_mhz"] == 88.1


def test_scroll_bars(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    r, sent, at = st.rf.radio, [], [(0, 0)]
    r.send, r.on = lambda **c: sent.append(c), True
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at[0])

    def mouse(kind, pos):
        at[0] = (int(pos[0]), int(pos[1]))
        st.handle(pygame.event.Event(kind, button=1, pos=at[0]))
        st.draw(win, True)

    def spot_on(bar, mhz):
        """Where a frequency is on the bar, in the window."""
        zone = next(h for h, _ in st.idv.wheels if h.h == bar.H + 6)
        return zone.x + 6 + bar.ax.px(mhz) - bar.ax.x, zone.centery
    mid = lambda v: (v[0] * v[1]) ** 0.5
    try:
        st.set_tab("identify")
        st.draw(win, True)
        bar = st.idv.bar
        mouse(pygame.MOUSEBUTTONDOWN, spot_on(bar, 450))                 # showing everything: goes in there
        assert abs(mid(st.idv.zoom) - 450) < 10 and not st.idv.viewing
        at[0] = tuple(map(int, spot_on(bar, 150)))                       # and the handle follows
        st.draw(win, True)
        assert abs(mid(st.idv.zoom) - 150) < 5
        mouse(pygame.MOUSEBUTTONUP, at[0])
        at[0] = (900, at[0][1])
        st.draw(win, True)
        assert abs(mid(st.idv.zoom) - 150) < 5                           # let go
        mouse(pygame.MOUSEBUTTONDOWN, spot_on(bar, 1766))
        assert st.idv.zoom[1] == pytest.approx(1766)
        mouse(pygame.MOUSEBUTTONUP, at[0])

        st.click_target(("signal", dict(signals.spot(146.5))))
        live = dict(e="live", freq=146.5e6, rate=RATE, center=146.75e6, mode="nfm", snr=20, open=True, loud=0.1, sound="ok",
                    rec=None, width=12500, custom=False)
        feed = lambda **kw: r.feed(dict(live, db=base64.b64encode(bytes(1024)).decode()) | kw)
        feed()
        st.draw(win, True)
        v = st.idv.viewer
        x, y = spot_on(v.bar, 146.75)
        mouse(pygame.MOUSEBUTTONDOWN, (x, y))
        assert v.view is None                                            # taking hold of it moves nothing
        at[0] = tuple(map(int, spot_on(v.bar, 462)))
        st.draw(win, True)
        assert abs(sum(v.view) / 2 - 462) < 4 and v.drag is None
        mouse(pygame.MOUSEBUTTONUP, at[0])
        v._sent_t = 0
        st.draw(win, True)
        assert sent[-1]["cmd"] == "view" and abs(sent[-1]["lo"] / 1e6 - v.view[0]) < 0.01
        st.draw(win, True)
        before = sum(v.view) / 2
        st.handle(pygame.event.Event(pygame.MOUSEWHEEL, y=-1))
        assert abs(sum(v.view) / 2 - before - 1.1) < 0.1                 # half a screen up
        v._reset()
        feed(rec=3.0)
        st.draw(win, True)
        mouse(pygame.MOUSEBUTTONDOWN, (x, y))
        assert v.view is None                                            # recording: stays
    finally:
        st.close()


def _voice(seconds, rate=dsp.AUDIO_RATE):
    """Something like speech: a gliding pitch with harmonics, in syllables."""
    t = np.arange(int(seconds * rate)) / rate
    ph = 2 * np.pi * np.cumsum(140 + 30 * np.sin(2 * np.pi * 1.3 * t)) / rate
    x = sum(np.sin(k * ph) / (1 + abs(k - 5)) for k in range(2, 20))
    return (x * np.clip(np.sin(2 * np.pi * 3 * t), 0, 1) / 4).astype(np.float32)


def test_scanner_stops_for_voice_only():
    from rfsurvey import scan
    rng = np.random.default_rng(1)
    n = BLOCK * 7
    t = np.arange(n) / RATE
    up = lambda a: np.interp(t, np.arange(len(a)) / dsp.AUDIO_RATE, a)
    fm = lambda audio, dev, f: 0.1 * np.exp(1j * (2 * np.pi * np.cumsum(audio * dev) / RATE + 2 * np.pi * f * t))
    symbols = np.repeat(rng.choice([-3, -1, 1, 3], int(0.7 * 4800) + 1), 10)[:int(0.7 * dsp.AUDIO_RATE)] / 3
    iq = (fm(up(_voice(0.7)), 4000, -600e3) + fm(up(symbols), 1800, -200e3) + fm(np.zeros(n), 0, 250e3)
          + fm(up(np.sin(2 * np.pi * 1000 * np.arange(int(0.7 * 48000)) / 48000)), 3000, 700e3))
    iq = (iq + rng.normal(0, 0.02, n) + 1j * rng.normal(0, 0.02, n)).astype(np.complex64)
    there = scan.active(iq[:BLOCK], 155e6, RATE, 154, 156, "nfm")
    assert len(there) == 4 and all(min(abs(f - g) for g in (154.4, 154.8, 155.25, 155.7)) < 0.003 for f in there)
    good = []
    for f in there:
        dem = dsp.Demod(RATE, BLOCK, "nfm")
        x = np.concatenate([dem(iq[k * BLOCK:(k + 1) * BLOCK], f * 1e6 - 155e6) for k in range(7)])[4800:]
        if scan.worth_hearing(scan.measure(x), "nfm"):
            good.append(round(f, 1))
    assert good == [154.4]                                    # not the data, the bare carrier or the steady tone


def test_scanner_never_visits_private_bands():
    from rfsurvey import scan
    for lo, hi, mode in scan.plan(None):
        for f in np.linspace(lo, hi - 0.001 if hi > lo else hi, 50):
            assert signals.may_record(float(f)), f
    assert scan.plan({"tv"}) == [] and scan.plan({"cell"}) == [] and scan.plan({"paging"}) == []
    assert all(b - a <= 2.0001 for lo, hi, m in scan.plan(None) if hi > lo for a, b in scan.windows(lo, hi))


def test_scanning_starts_only_from_its_button(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    r, sent = st.rf.radio, []
    r.send, r.on = lambda **c: sent.append(c), True
    labels = {}
    import station.identify_tab as it
    real = it.button

    def spy(surf, hits, offset, x, y, label, do, **kw):
        out = real(surf, hits, offset, x, y, label, do, **kw)
        labels[label] = hits[-1][0].center
        return out
    monkeypatch.setattr(it, "button", spy)

    def press(label):
        labels.clear()
        st.draw(win, True)
        st.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=labels[label]))
        labels.clear()
        st.draw(win, True)

    def stop(left=4.0, first=True):
        r.feed(dict(e="live", freq=98.3e6, db=base64.b64encode(bytes(1024)).decode(), rate=RATE, center=98e6, mode="wfm", snr=30,
                    open=True, loud=0.1, sound="ok", rec=None, width=200e3, custom=False,
                    stop=dict(mhz=98.3, mode="wfm", first=first, held=False, left=left)))
    try:
        assert sm.TAB_LABELS["identify"] == "RF SCANNER"
        st.set_tab("identify")
        assert not r.scan_on
        press("FM radio")
        assert not r.scan_on and not any(c["cmd"] == "scan" for c in sent)       # only shows it
        press("Scan FM radio")
        assert sent[-1]["cmd"] == "scan" and sent[-1]["kinds"] == ["fm"] and sent[-1]["stay"] == 5
        r.feed(dict(e="scan", mhz=89.0, mode="wfm"))
        st.draw(win, True)
        assert "Stay on this" not in labels and "scanning FM radio" in r.status() or not r.plugged
        stop()
        assert any(s["freq_mhz"] == 98.3 for s in r.signals())       # listed
        press("Stay on this")
        assert sent[-1] == dict(cmd="hold", on=True, mhz=98.3, mode="wfm") and "Continue scanning" in labels
        press("Continue scanning")
        assert sent[-1]["cmd"] == "hold" and not sent[-1]["on"]
        press("Skip")
        assert sent[-1]["cmd"] == "skip"
        press("Stop scanning")
        assert sent[-1]["cmd"] == "auto" and not r.scan_on
        press("Scan FM radio")
        assert r.scan_on
        stop()
        press("Open live view")
        assert sent[-1]["cmd"] == "listen" and sent[-1]["freq"] == 98.3e6 and st.idv.viewing
        st.idv.leave()
        labels.clear()
        st.draw(win, True)
        press("Scan FM radio")
        press(next(k for k in labels if k.startswith("Television")))
        assert sent[-1]["cmd"] == "auto" and not r.scan_on           # another category ends the scan
        assert not any(k.startswith("Scan ") for k in labels)        # nothing to hear here
        press(next(k for k in labels if k.startswith("All")))
        assert not r.scan_on
        press("Scan everything")
        assert sent[-1]["kinds"] is None
        st.set_tab("rf")
        assert sent[-1]["cmd"] == "auto"                             # leaving the page ends it
    finally:
        st.close()


def test_measuring_a_device_at_3_ft(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    key = "ble:5A:11:22:33:44:01"
    try:
        st.rf.book.feed_ble(key[4:], -52, 0x004C, 0x07, [], "buds")
        st.set_tab("identify")
        st.idv.show("ble")
        st.idv.sel = ("ble", key)
        st.draw(win, True)
        before = st.idv._far(st.idv.all_lists[2][0], "ble")

        def press():
            st.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=st.idv.near_btn.hit.center))
            st.draw(win, True)
        press()
        assert st.state["at_3ft"][key] == -52.0 and st.idv.sel              # and the window stays open
        lo, hi = st.idv._far(st.idv.all_lists[2][0], "ble")
        assert lo < 3.3 < hi and hi - lo < before[1] - before[0]
        st.rf.book.feed_ble("6B:99:22:33:44:07", -52, 0x004C, 0x07, [], "")     # the same phone with a new address
        st.draw(win, True)
        new = next(d for d in st.idv.all_lists[2] if d["key"] != key)
        a, b = st.idv._far(new, "ble")
        assert a < lo and hi < b and b / a < before[1] / before[0]              # still better than a guess
        st.rf.book.feed_ble("EF:99:22:33:44:08", -80, 0x004C, 0x12, [], "")     # a tracker farther away isn't listed above it
        st.draw(win, True)
        assert [d["rssi"] for d in st.idv.all_lists[2]] == [-52, -52, -80]
        st.state.toggle_mine(new["key"])
        st.draw(win, True)
        assert st.idv.all_lists[2][0]["key"] == new["key"]                      # yours come first
        press()
        assert st.state["at_3ft"] == {}
    finally:
        st.close()


def test_every_page_draws_and_opens_signals(monkeypatch, tmp_path):
    sm, st, win, pygame = _station(monkeypatch, tmp_path)
    r, sent = st.rf.radio, []
    r.send = lambda **c: sent.append(c)
    r.on = True
    try:
        avg, _, exact = _sweep([(98.3, 0.2, 30), (575, 6, 25), (875, 9, 30)])
        r.avg[:], r.peak[:], r.exact[:] = avg, avg, exact
        r.analyze(sm.time.time())
        for i in range(20):
            st.rf.book.feed_ap(f"00:11:22:33:44:{i:02X}", 1 + i % 13, -40 - i, i % 3 != 0, f"Net{i % 9}".encode().hex())
            st.rf.book.feed_ble(f"5A:11:22:33:44:{i:02X}", -45 - i, 0x004C, 0x10, [], "")
        st.draw(win, True)
        for page in ("rtl", "wifi", "ble", "cc", "rec"):
            st.click_target(("page", (page, None)))
            st.draw(win, True)
        st.idv.sel = ("wifi", "wifi:Net1")
        st.idv.page = "wifi"
        st.draw(win, True)
        for s in r.signals():
            st.click_target(("signal", s))
            assert st.tab == "identify" and st.idv.viewing
            r.feed(dict(e="live", freq=s["freq_mhz"] * 1e6, db=base64.b64encode(bytes(range(256)) * 4).decode(), rate=RATE,
                        center=s["freq_mhz"] * 1e6, mode=s["mode"], snr=20, open=True, loud=0.1, sound="none", rec=None))
            st.draw(win, True)
        assert any(c["cmd"] == "listen" and c["mode"] == "wfm" for c in sent)
        st.set_tab("rf")
        assert not st.idv.viewing and sent[-1] == {"cmd": "auto"}
    finally:
        st.close()
