"""Prakiraan langsung BMKG. Arsip pengamatan harian disimpan terpisah."""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import asyncio
import json
import math
import threading
import time

import httpx

from app.core.config import STORAGE_DIR

WIB = timezone(timedelta(hours=7))
URL = "https://api.bmkg.go.id/publik/prakiraan-cuaca"
ADM4 = "33.04.06.1012"
CACHE = STORAGE_DIR / "prakiraan-bmkg.json"
LOCK = threading.Lock()
_last_attempt = None
_failed = False


def _number(value, low, high):
    try:
        n = float(str(value).replace(",", "."))
        if math.isfinite(n) and low <= n <= high:
            return n
    except (TypeError, ValueError):
        pass
    return None


def parse(payload, today):
    if not isinstance(payload, dict) or (payload.get("lokasi") or {}).get("adm4") != ADM4:
        raise ValueError("Wilayah BMKG tidak cocok.")
    slots = defaultdict(dict)
    for region in payload.get("data") or []:
        if (region.get("lokasi") or {}).get("adm4", ADM4) != ADM4:
            continue
        for day in region.get("cuaca") or []:
            for item in day if isinstance(day, list) else []:
                if not isinstance(item, dict):
                    continue
                local = item.get("local_datetime")
                try:
                    dt = datetime.fromisoformat(local or item.get("utc_datetime") or item.get("datetime"))
                    if not dt.tzinfo:
                        dt = dt.replace(tzinfo=WIB if local else timezone.utc)
                    dt = dt.astimezone(WIB)
                except (ValueError, TypeError):
                    continue
                if not today <= dt.date() <= today + timedelta(days=3):
                    continue
                t = _number(item.get("t"), -10, 60)
                if t is None:
                    continue
                slots[dt.date()][dt] = (t, _number(item.get("hu"), 0, 100),
                                       _number(item.get("tp"), 0, 2000),
                                       str(item.get("weather_desc") or "")[:50])
    days = []
    for when, series in sorted(slots.items()):
        temp, hum, rain, desc = zip(*series.values())
        humidity = [v for v in hum if v is not None]
        common = Counter(d for d in desc if d).most_common(1)
        days.append(dict(date=when.isoformat(), low=min(temp), high=max(temp),
                         condition=common[0][0] if common else "Prakiraan suhu",
                         humidity=round(sum(humidity)/len(humidity)) if humidity else None,
                         rainfall=round(sum(rain),1) if None not in rain else None,
                         slots=len(series)))
    if not days:
        raise ValueError("Tidak ada prakiraan yang masih berlaku.")
    return days[:3]


def status():
    now = datetime.now(WIB)
    result = dict(source="BMKG", location="Krandegan, Banjarnegara", days=[],
                  updated=None, state="offline" if _failed else "loading")
    try:
        cached = json.loads(CACHE.read_text(encoding="utf-8"))
        age = (now - datetime.fromisoformat(cached["updated"])).total_seconds()
        days = [d for d in cached["days"] if d["date"] >= now.date().isoformat()
                and isinstance(d["low"], (int,float)) and isinstance(d["high"], (int,float))]
        if days and 0 <= age <= 86400:
            result.update(days=days, updated=cached["updated"],
                          state="cached" if _failed or age > 3700 else "online")
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return result


def sync(force=False):
    global _last_attempt, _failed
    with LOCK:
        if _last_attempt is not None and time.monotonic()-_last_attempt < 30:
            return status()
        saved = status()
        if not force and saved["state"] == "online":
            if (datetime.now(WIB)-datetime.fromisoformat(saved["updated"])).total_seconds() < 3500:
                return saved
        _last_attempt = time.monotonic()
        try:
            response = httpx.get(URL, params={"adm4": ADM4}, timeout=8, follow_redirects=True)
            response.raise_for_status()
            now = datetime.now(WIB)
            days = parse(response.json(), now.date())
            temp = CACHE.with_suffix(".tmp")
            temp.write_text(json.dumps(dict(days=days, updated=now.isoformat())), encoding="utf-8")
            temp.replace(CACHE)
            _failed = False
        except (httpx.HTTPError, OSError, TypeError, ValueError, AttributeError, OverflowError):
            _failed = True
        return status()


async def run():
    while True:
        info = await asyncio.to_thread(sync)
        if info["state"] == "online":
            elapsed = (datetime.now(WIB) - datetime.fromisoformat(info["updated"])).total_seconds()
            await asyncio.sleep(max(60, 3600 - elapsed))
        else:
            await asyncio.sleep(900)
