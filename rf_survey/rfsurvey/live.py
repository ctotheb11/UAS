"""Live view: a local web page that updates every 2 s while a survey runs.

The page is served only on 127.0.0.1 (this PC). "Stop & save" ends the survey
and writes the same JSON + HTML report as a normal survey. The page sections
are rendered by report.py, so the live view and the saved report match.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from . import __version__, ble, scanner, sdr, wifi
from .analyze import analyze
from .report import (CSS, LEVEL_TEXT, band24_html, ble_devices_html, connection_html, equipment_html, errors_html,
                     findings_html, glossary_html, sdr_html, verdict_html, wifi_html)
from .store import error_text, save

ABSENT = (sdr.SdrNotFound, scanner.ScannerNotFound)
OPTIONAL = ("sdr", "band24")  # add-on hardware that may simply not be plugged in

SAMPLE_EVERY_S = 2.0
MAX_HISTORY = 1800  # one hour of 2-second samples


class LiveSession:
    def __init__(
        self,
        site: str,
        note: str = "",
        duration_s: Optional[float] = None,
        out_dir: Path = Path("surveys"),
        baseline: Optional[Path] = None,
        do_wifi: bool = True,
        do_ble: bool = True,
        wifi_collector: Optional[wifi.WifiCollector] = None,
        ble_collector: Optional[ble.BleCollector] = None,
        do_sdr: bool = False,
        do_scanner: bool = False,
        sdr_collector: Optional[sdr.SdrCollector] = None,
        scanner_collector: Optional[scanner.ScannerCollector] = None,
        sdr_gain: float = 20.0,
        scanner_port: Optional[str] = None,
        progress=None,
        mode: str = "live",
    ) -> None:
        self.site, self.note, self.duration_s = site, note, duration_s
        self.progress, self.mode = progress, mode
        self.out_dir, self.baseline = Path(out_dir), baseline
        self.wifi = (wifi_collector or wifi.WifiCollector()) if do_wifi else None
        self.ble = (ble_collector or ble.BleCollector()) if do_ble else None
        self.sources: dict = {"wifi": self.wifi, "ble": self.ble}
        if do_sdr or sdr_collector:
            self.sources["sdr"] = sdr_collector or sdr.SdrCollector(gain_db=sdr_gain)
        if do_scanner or scanner_collector:
            self.sources["band24"] = scanner_collector or scanner.ScannerCollector(scanner_port)
        self.sources = {k: v for k, v in self.sources.items() if v is not None}
        self.errors: dict[str, str] = {}
        self.absent: dict[str, str] = {}
        self.discarded = False
        self.final_seen = threading.Event()  # the page has fetched the finished state
        self.stop = threading.Event()
        self.collected = threading.Event()
        self.done = threading.Event()
        self.status = "starting"
        self.started = datetime.now().astimezone()
        self.t0 = time.monotonic()
        self.t_end: Optional[float] = None
        self.history: list[dict] = []
        self.hist_lock = threading.Lock()
        self.json_path: Optional[Path] = None
        self.report_path: Optional[Path] = None
        self._last = (None, 0)

    # --- running ---------------------------------------------------------
    def start(self) -> None:
        threading.Thread(target=self._run, name="survey", daemon=True).start()
        threading.Thread(target=self._sample_loop, name="sampler", daemon=True).start()

    def elapsed(self) -> float:
        return (self.t_end or time.monotonic()) - self.t0

    def discard(self) -> None:
        """Stop the survey and throw its data away instead of saving it."""
        self.discarded = True
        self.stop.set()

    def _run(self) -> None:
        self.status = "running"
        try:
            asyncio.run(self._collect())
        except Exception as exc:  # unexpected failure outside the collectors
            self.errors["survey"] = error_text(exc)
        self.t_end = time.monotonic()
        self.collected.set()
        if self.discarded:
            self.status = "discarded"
            self.done.set()
            return
        self.status = "saving"
        try:
            self.json_path, self.report_path, _ = save(self.survey_dict(), self.out_dir, self.baseline)
            self.status = "done"
        except Exception as exc:
            self.errors["save"] = error_text(exc)
            self.status = "error"
        self.done.set()

    async def _collect(self) -> None:
        jobs = {}
        for name, col in self.sources.items():
            if name == "ble":
                jobs[name] = col.run(self.duration_s, self.stop, progress=self.progress)
            else:
                jobs[name] = asyncio.to_thread(col.run, self.duration_s, self.stop, progress=self.progress)
        async def guard(name: str, job) -> None:
            # Record a missing device or failure the moment it happens, so the live page shows it right away.
            try:
                await job
            except ABSENT as exc:
                self.absent[name] = str(exc)
            except Exception as exc:
                self.errors[name] = error_text(exc)

        await asyncio.gather(*(guard(name, job) for name, job in jobs.items()))

    def _sample_loop(self) -> None:
        while not self.collected.is_set():
            self.sample()
            self.collected.wait(SAMPLE_EVERY_S)

    def sample(self) -> None:
        t = self.elapsed()
        total = self.ble.total if self.ble else 0
        last_t, last_total = self._last
        rate = round((total - last_total) / (t - last_t), 1) if last_t is not None and t > last_t else None
        self._last = (t, total)
        point = {
            "t": round(t, 1),
            "ble_rate": rate,
            "ble_devices": len(self.ble.devices) if self.ble else None,
            "wifi_aps": len(self.wifi.seen) if self.wifi else None,
        }
        with self.hist_lock:
            self.history.append(point)
            del self.history[:-MAX_HISTORY]

    # --- reading ---------------------------------------------------------
    def survey_dict(self) -> dict:
        survey = {
            "format": 1,
            "tool_version": __version__,
            "site": self.site,
            "note": self.note,
            "started": self.started.isoformat(timespec="seconds"),
            "duration_s": round(self.elapsed(), 1),
            "mode": self.mode,
        }
        for name, col in self.sources.items():
            if name in self.errors:
                survey[name] = {"error": self.errors[name]}
            elif name in self.absent:
                survey[name] = {"absent": self.absent[name]}
            elif name in OPTIONAL and col.start is None:
                survey[name] = ({"absent": "Not connected."} if self.collected.is_set()
                                else {"pending": "Looking for the device..."})
            else:
                survey[name] = col.snapshot()
        return survey

    @staticmethod
    def _working(survey: dict, key: str) -> bool:
        d = survey.get(key)
        return bool(d) and not (d.get("error") or d.get("absent") or d.get("pending"))

    def state(self) -> dict:
        survey = self.survey_dict()
        analysis = analyze(survey)
        stats = analysis["stats"]
        w, b = survey.get("wifi") or {}, survey.get("ble") or {}
        has_wifi = w.get("bss") is not None
        has_ble = b.get("devices") is not None
        with self.hist_lock:
            hist = list(self.history)
        rate_now = next((p["ble_rate"] for p in reversed(hist) if p["ble_rate"] is not None), None)
        counts = []
        if has_wifi:
            counts.append(f"{stats.get('wifi_aps_24', 0)} Wi-Fi networks on 2.4 GHz")
        if has_ble:
            counts.append(f"{stats.get('ble_devices', 0)} Bluetooth devices")
        return {
            "site": self.site,
            "status": self.status,
            "elapsed_s": round(self.elapsed(), 1),
            "duration_s": self.duration_s,
            "overall": analysis["overall"],
            "overall_text": LEVEL_TEXT.get(analysis["overall"], analysis["overall"]),
            "counts": " · ".join(counts),
            "errors": self.errors,
            "has_wifi": has_wifi,
            "has_ble": has_ble,
            "ble_rate_now": rate_now,
            "verdict_html": verdict_html(analysis, survey),
            "equipment_html": equipment_html(survey),
            "connection_html": connection_html(survey),
            "errors_html": errors_html(survey),
            "findings_html": findings_html(analysis),
            "band24_html": band24_html(survey["band24"]) if self._working(survey, "band24") else "",
            "sdr_html": sdr_html(survey["sdr"]) if self._working(survey, "sdr") else "",
            "wifi_html": wifi_html(w) if has_wifi else "",
            "ble_devices_html": ble_devices_html(b) if has_ble else "",
            "history": hist,
            "report_url": "/report" if self.report_path else None,
            "report_path": str(self.report_path.resolve()) if self.report_path else None,
        }


# --- web server ----------------------------------------------------------

def serve(session: LiveSession, port: int = 8766, tries: int = 10) -> tuple[ThreadingHTTPServer, int]:
    """Start the web server in a background thread. Returns (server, port actually used)."""
    last_exc: Optional[OSError] = None
    for p in range(port, port + tries):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), _handler(session, p))
        except OSError as exc:  # port in use
            last_exc = exc
            continue
        threading.Thread(target=server.serve_forever, name="http", daemon=True).start()
        return server, p
    raise OSError(f"No free port between {port} and {port + tries - 1}: {last_exc}")


def _handler(session: LiveSession, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            if self.headers.get("Host", "") in allowed_hosts:
                return True
            self._send(403, b"Forbidden", "text/plain")
            return False

        def do_GET(self) -> None:
            if not self._host_ok():
                return
            path = self.path.split("?", 1)[0]
            if path == "/":
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/api/state":
                state = session.state()
                self._send(200, json.dumps(state).encode("utf-8"), "application/json")
                if state["status"] in ("done", "error", "discarded"):
                    session.final_seen.set()
            elif path == "/report" and session.report_path:
                self._send(200, session.report_path.read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(404, b"Not found", "text/plain")

        def do_POST(self) -> None:
            if not self._host_ok():
                return
            # The custom header can't be sent cross-site without a CORS preflight we never allow.
            trusted = self.headers.get("X-RFSurvey") == "1"
            if self.path == "/api/stop" and trusted:
                session.stop.set()
                self._send(200, b'{"ok":true}', "application/json")
            elif self.path == "/api/discard" and trusted:
                session.discard()
                self._send(200, b'{"ok":true}', "application/json")
            else:
                self._send(404, b"Not found", "text/plain")

    return Handler


EXTRA_CSS = """
header{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-start;justify-content:space-between}
.status{display:inline-flex;align-items:center;gap:8px;font-weight:600;margin-top:4px}
.pulse{width:10px;height:10px;border-radius:50%;background:var(--green);animation:p 1.4s infinite}
@keyframes p{0%{opacity:1}50%{opacity:.25}100%{opacity:1}}
button{font:inherit;font-weight:600;padding:10px 18px;border-radius:8px;border:0;background:var(--red);color:#fff;cursor:pointer}
button:disabled{background:var(--muted);cursor:default}
.actions{display:flex;gap:8px;flex-wrap:wrap}
button.secondary{background:transparent;color:var(--text);border:1px solid var(--line)}
button.secondary:hover:not(:disabled){border-color:var(--muted)}
button.secondary:disabled{background:transparent;color:var(--muted)}
.done{border-left-color:var(--green)}
@media (prefers-reduced-motion:reduce){.pulse{animation:none}}
"""

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>RF Survey Live</title><style>/*CSS*/</style></head><body><main>
<header><div><h1 id="site">RF Survey</h1>
<div class="status"><span class="pulse" id="pulse"></span><span id="status">Starting...</span></div>
<div class="muted small" id="counts"></div></div>
<div class="actions"><button id="discard" class="secondary">Close without saving</button>
<button id="stop">Stop &amp; save</button></div></header>
<div id="banner"></div>
<div id="equipment"></div><div id="connection"></div>
<div id="verdict"></div><div id="errors"></div>
<h2>What we found</h2>
<div class="muted">Updates every 2 seconds. Most important first. The marker on each scale shows where this spot sits.</div>
<div id="findings"></div>
<div id="bleSection"><h2>Bluetooth activity over time</h2>
<div class="muted">Bluetooth messages heard per second. Walk the roof and watch it: a jump means you're getting close to
a busy Bluetooth source. <span id="rateNow"></span></div>
<div class="card" id="rate"></div></div>
<div id="band24"></div>
<div id="sdr"></div>
<div id="wifi"></div>
<div id="bleDevices"></div>
<h2>Help</h2>
/*GLOSSARY*/
<p class="muted" id="conn"></p>
</main><script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const mmss = s => { s = Math.max(0, Math.floor(s)); return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };

// Replace a section's HTML but keep any "details" boxes the user opened.
function setHTML(id, html) {
  const el = $(id);
  if (el.dataset.html === html) return;
  const open = new Set([...el.querySelectorAll('details[open] > summary')].map(s => s.textContent.replace(/\\(.*\\)/, '')));
  el.innerHTML = html;
  el.dataset.html = html;
  el.querySelectorAll('details > summary').forEach(s => {
    if (open.has(s.textContent.replace(/\\(.*\\)/, ''))) s.parentElement.open = true;
  });
}

function rateChart(hist) {
  const pts = hist.filter(p => p.ble_rate !== null);
  if (pts.length < 2) { $('rate').innerHTML = '<div class="muted">Collecting...</div>'; return; }
  const W = 940, H = 170, pl = 40, pr = 12, pt = 10, pb = 24;
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t;
  const vmax = Math.max(10, ...pts.map(p => p.ble_rate)) * 1.1;
  const x = t => pl + (t - t0) / Math.max(t1 - t0, 1) * (W - pl - pr);
  const y = v => pt + (1 - v / vmax) * (H - pt - pb);
  let s = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Bluetooth messages per second over time">`;
  for (const f of [0, 0.5, 1]) {
    const v = vmax * f;
    s += `<line x1="${pl}" x2="${W - pr}" y1="${y(v)}" y2="${y(v)}" stroke="var(--grid)"/>` +
         `<text x="${pl - 6}" y="${y(v) + 4}" text-anchor="end">${Math.round(v)}</text>`;
  }
  s += `<polyline fill="none" stroke="var(--ble)" stroke-width="2.5" stroke-linejoin="round" points="` +
       pts.map(p => x(p.t).toFixed(1) + ',' + y(p.ble_rate).toFixed(1)).join(' ') + '"/>';
  s += `<text x="${pl}" y="${H - 6}">${mmss(t0)}</text><text x="${W - pr}" y="${H - 6}" text-anchor="end">${mmss(t1)}</text></svg>`;
  $('rate').innerHTML = s;
}

function render(s) {
  $('site').textContent = s.site;
  document.title = 'RF Survey Live - ' + s.site;
  const limit = s.duration_s ? ' of ' + mmss(s.duration_s) : '';
  const label = {starting: 'Starting...', running: 'Listening ' + mmss(s.elapsed_s) + limit,
                 saving: 'Saving...', done: 'Finished after ' + mmss(s.elapsed_s), error: 'Stopped with an error',
                 discarded: 'Closed without saving'};
  $('status').textContent = label[s.status] || s.status;
  $('pulse').style.display = s.status === 'running' ? '' : 'none';
  $('counts').textContent = s.counts;
  setHTML('equipment', s.equipment_html);
  setHTML('connection', s.connection_html);
  setHTML('band24', s.band24_html);
  setHTML('sdr', s.sdr_html);
  setHTML('verdict', s.verdict_html);
  setHTML('errors', s.errors_html + (s.errors.save ? `<div class="note err"><strong>Saving failed:</strong> ${esc(s.errors.save)}</div>` : ''));
  setHTML('findings', s.findings_html);
  setHTML('wifi', s.wifi_html);
  setHTML('bleDevices', s.ble_devices_html);
  $('bleSection').style.display = s.has_ble ? '' : 'none';
  if (s.has_ble) {
    rateChart(s.history);
    $('rateNow').textContent = s.ble_rate_now == null ? '' : 'Right now: ' + s.ble_rate_now + ' per second.';
  }
}

function lockButtons(stopText, discardText) {
  $('stop').disabled = true; $('discard').disabled = true;
  if (stopText) $('stop').textContent = stopText;
  if (discardText) $('discard').textContent = discardText;
}

function finished(s) {
  if (s.status === 'discarded') {
    lockButtons('Stop & save', 'Closed');
    $('banner').innerHTML = '<div class="note"><strong>Closed without saving.</strong> Nothing from this survey was kept.' +
      '<div class="muted small">The survey program has stopped. You can close this page.</div></div>';
    return;
  }
  lockButtons('Saved');
  $('banner').innerHTML = s.report_url
    ? `<div class="note done"><strong>Survey saved.</strong> <a href="${esc(s.report_url)}" target="_blank">Open the full report</a>` +
      `<div class="muted small">${esc(s.report_path)}</div><div class="muted small">You can close this page and the black window now.</div></div>`
    : '<div class="note err">The survey stopped but could not be saved. See the errors below.</div>';
}

async function poll() {
  try {
    const r = await fetch('/api/state', {cache: 'no-store'});
    const s = await r.json();
    $('conn').textContent = '';
    render(s);
    if (['done', 'error', 'discarded'].includes(s.status)) { finished(s); return; }
  } catch (e) {
    $('conn').textContent = 'Lost connection to the survey program. Is the black window still open?';
  }
  setTimeout(poll, 2000);
}

async function send(path) {
  try { await fetch(path, {method: 'POST', headers: {'X-RFSurvey': '1'}}); return true; }
  catch (e) { $('stop').disabled = false; $('discard').disabled = false; return false; }
}

$('stop').addEventListener('click', async () => {
  lockButtons('Saving...');
  if (!await send('/api/stop')) $('stop').textContent = 'Stop & save';
});

$('discard').addEventListener('click', async () => {
  if (!confirm('Close without saving?\\n\\nNothing from this survey will be kept.')) return;
  lockButtons(null, 'Closing...');
  if (!await send('/api/discard')) $('discard').textContent = 'Close without saving';
});
poll();
</script></body></html>""".replace("/*CSS*/", CSS + EXTRA_CSS).replace("/*GLOSSARY*/", glossary_html())
