#!/usr/bin/env python3
"""Fetch visitor statistics from GoatCounter and write _data/visitors.json.

Runs daily in GitHub Actions (.github/workflows/pages.yml) right before the site is built.
Needs two settings:
  GOATCOUNTER_TOKEN  – API key with the "Read statistics" permission (stored as a repo secret)
  GOATCOUNTER_SITE   – your GoatCounter code, e.g. "endarzboy" (read from _config.yml if not set)

If the token is missing or GoatCounter can't be reached, the existing file is left as is,
so the site still builds. Only standard-library Python is used.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_data" / "visitors.json"


def config_value(key):
    """Tiny reader for `key: value` lines under `analytics:` in _config.yml."""
    text = (ROOT / "_config.yml").read_text(encoding="utf-8")
    m = re.search(r"^analytics:\s*\n((?:[ \t]+.*\n?)+)", text, flags=re.M)
    if not m:
        return ""
    for line in m.group(1).splitlines():
        k, _, v = line.strip().partition(":")
        if k.strip() == key:
            return v.split("#", 1)[0].strip().strip('"').strip("'")
    return ""


def api(site, token, path, **params):
    url = f"https://{site}.goatcounter.com/api/v0{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "endarzboy.github.io visitor-stats",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            time.sleep(0.3)  # stay well under GoatCounter's 4 requests/second limit
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"{path} -> HTTP {e.code}: {body}") from None


def diagnose(site, token, since, end):
    """Try a few request variations and print which ones GoatCounter accepts."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    yday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    probes = [
        ("me", "/me", {}),
        ("total, no range", "/stats/total", {}),
        ("total, since..now", "/stats/total", {"start": f"{since}T00:00:00Z", "end": end}),
        ("total, yesterday..now", "/stats/total", {"start": f"{yday}T00:00:00Z", "end": end}),
        ("total, today..now", "/stats/total", {"start": f"{today}T00:00:00Z", "end": end}),
        ("total, since day only", "/stats/total", {"start": f"{since}T00:00:00Z", "end": f"{since}T23:00:00Z"}),
        ("hits, since..now", "/stats/hits", {"start": f"{since}T00:00:00Z", "end": end, "limit": 5}),
        ("locations, since..now", "/stats/locations", {"start": f"{since}T00:00:00Z", "end": end, "limit": 5}),
    ]
    for label, path, params in probes:
        try:
            r = api(site, token, path, **params)
            info = {k: r[k] for k in ("total", "total_utc") if isinstance(r, dict) and k in r}
            print(f"  diag ok    {label} {info}")
        except Exception as e:
            print(f"  diag FAIL  {label}: {e}")
        time.sleep(0.3)


def main():
    token = os.environ.get("GOATCOUNTER_TOKEN", "").strip()
    site = os.environ.get("GOATCOUNTER_SITE", "").strip() or config_value("goatcounter")
    since = config_value("counting_since") or "2026-12-01"
    if not token or not site:
        print("visitor stats: GOATCOUNTER_TOKEN or site code missing; keeping existing data")
        return 0

    start = f"{since}T00:00:00Z"
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    end = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    rng = {"start": start, "end": end}

    try:
        total = api(site, token, "/stats/total", **rng)

        countries, regions, offset = {}, {}, 0
        while True:
            page = api(site, token, "/stats/locations", limit=100, offset=offset, **rng)
            for s in page.get("stats", []):
                loc = (s.get("id") or "").upper()
                if not loc:
                    continue  # unknown location
                code = loc.split("-")[0]
                if "-" in loc:  # a region (e.g. AE-DU); only used if the country itself is missing
                    regions[code] = regions.get(code, 0) + int(s.get("count") or 0)
                    continue
                c = countries.setdefault(code, {"code": code, "name": s.get("name") or code, "count": 0})
                c["count"] += int(s.get("count") or 0)
            if not page.get("more"):
                break
            offset += 100
        for code, n in regions.items():
            countries.setdefault(code, {"code": code, "name": code, "count": n})

        hits = api(site, token, "/stats/hits", limit=100, **rng).get("hits", [])
    except Exception as e:  # network/API problem: keep the last good data
        print(f"visitor stats: could not fetch ({e}); keeping existing data")
        diagnose(site, token, since, end)
        return 0

    pages = [{"path": h.get("path"), "count": int(h.get("count") or 0)} for h in hits if not h.get("event")]
    cv = sum(p["count"] for p in pages if (p["path"] or "").rstrip("/") in ("/cv", "/cv/index.html"))
    data = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "since": since,
        "total": int(total.get("total_utc") or total.get("total") or 0),
        "cv": cv,
        "countries": sorted(countries.values(), key=lambda c: -c["count"]),
        "pages": sorted(pages, key=lambda p: -p["count"])[:20],
    }
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"visitor stats: {data['total']} visitors from {len(data['countries'])} countries; CV {cv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
