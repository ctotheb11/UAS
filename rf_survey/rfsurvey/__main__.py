"""Command line: python -m rfsurvey {live,survey,report,check} ..."""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
import webbrowser
from pathlib import Path

from . import ble, live, scanner, sdr, wifi
from .report import LEVEL_TEXT
from .store import load, write_report


def say(msg: str) -> None:
    print(f"  {msg}", flush=True)


def print_summary(analysis: dict, html_path: Path) -> None:
    print(f"\nOverall: {LEVEL_TEXT.get(analysis['overall'], analysis['overall']).upper()}")
    for c in analysis["findings"]:
        print(f"  [{LEVEL_TEXT.get(c['level'], c['level']):>9}] {c['plain']}")
    print(f"\nReport: {html_path.resolve()}")


def make_session(args, site: str, duration, progress=None, mode="live") -> live.LiveSession:
    return live.LiveSession(
        site, args.note, duration, args.out, args.baseline,
        do_wifi=not args.no_wifi, do_ble=not args.no_ble,
        do_sdr=not args.no_sdr, do_scanner=not args.no_scanner,
        sdr_gain=args.sdr_gain, scanner_port=args.scanner_port,
        progress=progress, mode=mode,
    )


def report_absent(session: live.LiveSession) -> None:
    for name, msg in session.absent.items():
        print(f"  Skipped {'RTL-SDR' if name == 'sdr' else '2.4 GHz scanner'}: {msg}")


def cmd_survey(args) -> int:
    if all((args.no_wifi, args.no_ble, args.no_sdr, args.no_scanner)):
        print("Nothing to do: every source is turned off.")
        return 2
    print(f"Surveying '{args.site}' for {args.duration:g} s. Keep the PC where the Scout is (or will be) mounted.")
    session = make_session(args, args.site, args.duration, progress=say, mode="survey")
    session._run()  # runs every source for the duration, then saves
    report_absent(session)
    for name, msg in session.errors.items():
        print(f"  {name} failed: {msg}")
    if not session.report_path:
        print("The survey could not be saved.")
        return 1
    from .analyze import analyze
    print(f"\nData:   {session.json_path.resolve()}")
    print_summary(analyze(session.survey_dict()), session.report_path)
    if args.open:
        webbrowser.open(session.report_path.resolve().as_uri())
    return 0


def cmd_live(args) -> int:
    if all((args.no_wifi, args.no_ble, args.no_sdr, args.no_scanner)):
        print("Nothing to do: every source is turned off.")
        return 2
    site = args.site
    if not site:
        try:
            site = input("Site name (e.g. Main St roof NE corner): ").strip()
        except EOFError:
            site = ""
    site = site or "Unnamed site"
    session = make_session(args, site, args.duration or None)
    server, port = live.serve(session, args.port)
    url = f"http://127.0.0.1:{port}/"
    session.start()
    print(f"\nLive view for '{site}': {url}")
    print("Keep this window open. Press 'Stop & save' on the page (or Ctrl+C here) to finish.\n")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        while not session.done.wait(0.5):
            pass
        if session.status == "discarded":
            print("Closed without saving.")
            session.final_seen.wait(5)  # let the page pick up the final status before we stop serving it
            return 0
        print(f"Saved report: {session.report_path.resolve() if session.report_path else '(not saved)'}")
        print("The live page stays open until you close this window (or press Ctrl+C).")
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        if not session.done.is_set():
            print("\nStopping and saving...")
            session.stop.set()
            session.done.wait(30)
            if session.report_path:
                print(f"Saved report: {session.report_path.resolve()}")
    finally:
        server.shutdown()
    return 0


def cmd_report(args) -> int:
    survey = load(args.survey)
    html_path = args.survey.with_suffix(".html")
    analysis = write_report(survey, html_path, args.baseline)
    print_summary(analysis, html_path)
    if args.open:
        webbrowser.open(html_path.resolve().as_uri())
    return 0


def cmd_check(_args) -> int:
    ok = True
    print(f"Python {sys.version.split()[0]}")
    try:
        with wifi.WlanClient() as client:
            ifaces = client.interfaces()
            if not ifaces:
                print("Wi-Fi:            FAIL - no Wi-Fi adapter found")
                ok = False
            else:
                guid, name = ifaces[0]
                n = len(client.bss_list(guid))
                conn = client.connection(guid)
                print(f"Wi-Fi:            OK - {name}, {n} networks in cache")
                if conn:
                    print(f"                  NOTE - connected to '{conn['ssid']}'. Disconnect before a survey.")
    except wifi.WifiError as exc:
        print(f"Wi-Fi:            FAIL - {exc}")
        ok = False
    try:
        result = asyncio.run(ble.survey_ble(5))
        print(f"Bluetooth:        OK - {len(result['devices'])} devices heard in 5 s")
    except ble.BleError as exc:
        print(f"Bluetooth:        FAIL - {exc}")
        ok = False
    tool = sdr.find_rtl_power()
    if tool:
        print(f"RTL-SDR software: OK - {tool[-1]}")
    else:
        print("RTL-SDR software: not installed (unzip the RTL-SDR Blog release into rf-survey\\tools)")
    try:
        ports = scanner.candidate_ports()
        if ports:
            print("ESP32 scanner:    found " + ", ".join(f"{p} ({n})" for p, n in ports))
            c = scanner.ScannerCollector()
            try:
                c.run(8)
                snap = c.snapshot()
                cc = {True: "connected", False: "not connected", None: "unknown"}[snap["cc2500"]]
                print(f"                  firmware OK on {c.port}; CC2500 {cc}; "
                      f"{sum(1 for ch in (snap['wifi'] or {}).get('channels', []) if ch['listened_s'])} Wi-Fi channels "
                      f"and {(snap['ble'] or {}).get('devices', 0)} Bluetooth devices heard in 8 s")
            except (scanner.ScannerNotFound, scanner.ScannerError) as exc:
                print(f"                  {exc}")
        else:
            print("ESP32 scanner:    not plugged in")
    except scanner.ScannerError as exc:
        print(f"ESP32 scanner:    FAIL - {exc}")
        ok = False
    return 0 if ok else 1


def _common(sp) -> None:
    sp.add_argument("--note", default="", help="free-text note saved with the survey")
    sp.add_argument("--baseline", type=Path, help="JSON from a known-good site to compare against")
    sp.add_argument("--out", type=Path, default=Path("surveys"), help="output folder (default ./surveys)")
    sp.add_argument("--no-wifi", action="store_true", help="skip the Wi-Fi scan")
    sp.add_argument("--no-ble", action="store_true", help="skip the Bluetooth scan")
    sp.add_argument("--no-sdr", action="store_true", help="skip the RTL-SDR, even if plugged in")
    sp.add_argument("--no-scanner", action="store_true", help="skip the ESP32 2.4 GHz scanner, even if plugged in")
    sp.add_argument("--sdr-gain", type=float, default=20.0, help="RTL-SDR gain in dB (default 20; lower it near "
                    "very strong transmitters)")
    sp.add_argument("--scanner-port", help="serial port of the ESP32 scanner, e.g. COM5 (default: find it)")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="rfsurvey", description="Rooftop RF survey for Dronetag Scout sites.")
    sub = p.add_subparsers(dest="cmd", required=True)

    lv = sub.add_parser("live", help="survey with a live dashboard in the browser")
    lv.add_argument("--site", help="site name (asked for if left out)")
    lv.add_argument("--duration", type=float, default=0, help="seconds to listen (default 0 = until you press Stop)")
    lv.add_argument("--port", type=int, default=8766, help="local port for the dashboard (default 8766)")
    lv.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    _common(lv)
    lv.set_defaults(func=cmd_live)

    s = sub.add_parser("survey", help="run a fixed-length survey and write a report")
    s.add_argument("--site", required=True, help='site name, e.g. "Main St roof NE corner"')
    s.add_argument("--duration", type=float, default=120, help="seconds to listen (default 120)")
    s.add_argument("--open", action="store_true", help="open the report in a browser when done")
    _common(s)
    s.set_defaults(func=cmd_survey)

    r = sub.add_parser("report", help="rebuild the HTML report from a saved survey JSON")
    r.add_argument("survey", type=Path)
    r.add_argument("--baseline", type=Path)
    r.add_argument("--open", action="store_true")
    r.set_defaults(func=cmd_report)

    c = sub.add_parser("check", help="check which radios and add-ons are ready on this PC")
    c.set_defaults(func=cmd_check)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
