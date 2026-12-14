"""Feed profiles: one entry per aircraft video link (config/feeds.yaml)."""

from __future__ import annotations
from dataclasses import dataclass, field
import os
import yaml

CONFIG_DIR = os.path.join(os.path.dirname(__file__), "config")


@dataclass
class Feed:
    key: str
    name: str
    source: str
    opts: dict = field(default_factory=dict)
    notes: str = ""


def load_feeds(path: str | None = None):
    path = path or os.path.join(CONFIG_DIR, "feeds.yaml")
    with open(path) as f:
        data = yaml.safe_load(f)
    feeds = {}
    for key, m in (data.get("feeds") or {}).items():
        if m.get("enabled", True) is False:
            continue
        feeds[key] = Feed(key=key, name=m.get("name", key), source=m["source"],
                          opts=m.get("opts", {}) or {}, notes=m.get("notes", ""))
    order = list(feeds)
    active = data.get("active", order[0])
    if active not in feeds:
        active = order[0]
    return feeds, order, active
