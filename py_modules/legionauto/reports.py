"""Community reports from Deck Verified (deckverified.games) for the same Legion Go model.

Only numbers are used from a report: frame limit, power limit and resolution, each checked against
the device. Launch options in reports are never applied, because they can run any command.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from .store import JsonStore

URL = "https://deckverified.games/deck-verified/api/v1/game_details"
MAX_BYTES = 4 * 1024 * 1024
CACHE_SECONDS = 7 * 24 * 3600
EMPTY_SECONDS = 24 * 3600
GAP_SECONDS = 1.2  # the site allows 120 requests in 2 minutes
CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem", "/etc/pki/tls/certs/ca-bundle.crt")
# Reports that use frame generation or a mod for it: their frame rates aren't what the game does by itself.
_FRAMEGEN = re.compile(r"lsfg|fgmod|lossless|frame ?gen|\bmfg\b|\bfg\b", re.I)
# Most people leave Steam's resolution at Default and set the game's own: "- **RESOLUTION:** 1920x1200".
_IN_GAME = re.compile(r"^[-*\s]*resolution[:*\s]*([0-9]{3,4}\s*[xX×]\s*[0-9]{3,4})\b", re.I | re.M)
_RES = re.compile(r"^\s*([1-9][0-9]{2,3})\s*[xX×]\s*([1-9][0-9]{2,3})\s*$")


class Unavailable(Exception):
    pass


def download(appid: int, timeout: float = 6.0) -> dict[str, Any]:
    """Blocking: run it in a thread."""
    ca = next((f for f in CA_FILES if os.path.isfile(f)), None)
    url = f"{URL}?{urllib.parse.urlencode({'appid': int(appid)})}"
    req = urllib.request.Request(url, headers={"User-Agent": "LegionAutoSettings/0.4", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context(cafile=ca)) as res:
            if res.status == 204:
                return {"reports": []}
            raw = res.read(MAX_BYTES + 1)
        data = json.loads(raw) if len(raw) <= MAX_BYTES else None
    except (OSError, ValueError, urllib.error.URLError) as e:
        raise Unavailable(str(e)) from None
    if not isinstance(data, dict):
        raise Unavailable("unexpected reply")
    return data


def _int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    m = re.search(r"\d+", str(value))
    return int(m.group(0)) if m else None


def _model(name: str) -> Optional[str]:
    """Which Legion Go a report is from, by the name Deck Verified gives it."""
    n = " ".join(name.casefold().split())
    if "legion go" not in n:
        return None
    tail = n.split("legion go", 1)[1].strip()
    if tail.startswith("s"):
        return "go-s"
    if tail.startswith("2"):
        return "go-2"
    return "go"


def _same_device(name: str, device: dict[str, Any]) -> bool:
    if _model(name) != device["id"]:
        return False
    # The Legion Go S comes with two very different chips under one name.
    return device["id"] != "go-s" or (("z2" in name.casefold()) == device["weak"])


def pick(data: dict[str, Any], device: dict[str, Any]) -> list[dict[str, Any]]:
    """Reports from this model, best first, reduced to {fps, cap, tdp, resolution, url}."""
    out = []
    for r in data.get("reports") or []:
        if not isinstance(r, dict) or not isinstance(r.get("data"), dict):
            continue
        d = r["data"]
        if not _same_device(str(d.get("device") or ""), device):
            continue
        text = " ".join(str(d.get(k) or "") for k in ("summary", "custom_launch_options", "additional_notes"))
        if _FRAMEGEN.search(text):
            continue
        cap = _int(d.get("frame_limit"))
        if str(d.get("disable_frame_limit") or "").strip().casefold() == "on":
            cap = None
        fps = cap or _int(d.get("target_framerate"))
        if not fps or not 20 <= fps <= 144:
            continue
        lo, hi = device["tdp"]
        tdp = _int(d.get("tdp_limit"))
        res = _RES.match(str(d.get("game_resolution") or ""))
        if not res and (shown := _IN_GAME.search(str(d.get("game_display_settings") or ""))):
            res = _RES.match(shown.group(1))
        w, h = (int(res.group(1)), int(res.group(2))) if res else (0, 0)
        votes = r.get("reactions") if isinstance(r.get("reactions"), dict) else {}
        url = str(r.get("html_url") or "")
        out.append({
            "fps": fps, "cap": cap, "tdp": tdp if tdp and lo <= tdp <= hi else None,
            "resolution": f"{w}x{h}" if 640 <= w <= device["panel"][0] and 360 <= h <= device["panel"][1] else None,
            "url": url if url.startswith("https://github.com/DeckSettings/") else "",
            "score": (_int(votes.get("reactions_thumbs_up")) or 0) - (_int(votes.get("reactions_thumbs_down")) or 0),
            "date": str(r.get("updated_at") or r.get("created_at") or "")})
    return sorted(out, key=lambda r: (r["score"], r["date"]), reverse=True)


class Reports:
    def __init__(self, cache: JsonStore, fetch=download, now=time.time, sleep=time.sleep):
        self.cache, self.fetch, self.now, self.sleep = cache, fetch, now, sleep
        self.last = 0.0
        self.saved: Optional[dict[str, Any]] = None  # the cache file's contents, read once
        self.down_until = 0.0  # after a failure, don't make every other game wait for a timeout too

    def cached(self, appid: int, device: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
        if self.saved is None:
            self.saved = self.cache.load()
        hit = self.saved["games"].get(str(appid))
        if not hit or hit.get("device") != device["id"]:
            return None
        age = self.now() - hit["at"]
        return hit["reports"] if 0 <= age < (CACHE_SECONDS if hit["reports"] else EMPTY_SECONDS) else None

    def get(self, appid: int, device: dict[str, Any]) -> list[dict[str, Any]]:
        """Blocking. Raises Unavailable when offline and nothing is saved."""
        hit = self.cached(appid, device)
        if hit is not None:
            return hit
        if self.now() < self.down_until:
            raise Unavailable("tried a moment ago")
        self.sleep(max(0.0, min(GAP_SECONDS, self.last + GAP_SECONDS - self.now())))
        self.last = self.now()
        try:
            found = pick(self.fetch(appid), device)[:5]
        except Unavailable:
            self.down_until = self.now() + 300
            raise
        self.saved["games"][str(appid)] = {"device": device["id"], "at": self.now(), "reports": found}
        self.cache.save(self.saved)
        return found
