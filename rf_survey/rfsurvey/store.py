"""Saving and loading surveys (JSON data + HTML report)."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from . import ble, scanner, sdr, wifi
from .analyze import analyze
from .report import render


def error_text(exc: BaseException) -> str:
    if isinstance(exc, (wifi.WifiError, ble.BleError, sdr.SdrError, sdr.SdrNotFound,
                        scanner.ScannerError, scanner.ScannerNotFound)):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def slugify(site: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", site).strip("-").lower() or "site"


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_report(survey: dict, html_path: Path, baseline_path: Optional[Path]) -> dict:
    analysis = analyze(survey)
    baseline = load(baseline_path) if baseline_path else None
    html = render(survey, analysis, baseline, analyze(baseline) if baseline else None)
    Path(html_path).write_text(html, encoding="utf-8")
    return analysis


def save(survey: dict, out_dir: Path, baseline_path: Optional[Path] = None) -> tuple[Path, Path, dict]:
    """Write <out_dir>/<timestamp>_<site>.json and .html. Returns (json, html, analysis)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    started = datetime.fromisoformat(survey["started"])
    stem = out_dir / f"{started:%Y%m%d-%H%M%S}_{slugify(survey.get('site', ''))}"
    json_path, html_path = stem.with_suffix(".json"), stem.with_suffix(".html")
    json_path.write_text(json.dumps(survey, indent=2), encoding="utf-8")
    analysis = write_report(survey, html_path, baseline_path)
    return json_path, html_path, analysis
