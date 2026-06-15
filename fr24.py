"""
FlightRadar24 data client.

Fetches flight information by flight number using the same public JSON endpoint
that powers https://www.flightradar24.com/data/flights/<number> and normalises
it into a flat snapshot used by the rest of the app.

Pure standard library (urllib) so the project needs no third-party packages.

NOTE: api.flightradar24.com must be reachable from wherever this runs. If your
environment has an egress allowlist (e.g. Claude Code on the web), add the host
`api.flightradar24.com`. When the host is unreachable you can run with
FLY_DEMO=1 to use synthetic data so the UI is still fully usable offline.
"""

import json
import os
import time
import hashlib
import urllib.request
import urllib.parse
import urllib.error

FR24_URL = "https://api.flightradar24.com/common/v1/flight/list.json"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
}

DEMO = os.environ.get("FLY_DEMO", "").lower() in ("1", "true", "yes", "on")


def _dig(obj, *keys, default=None):
    """Safely walk nested dicts/lists."""
    cur = obj
    for k in keys:
        if isinstance(cur, dict):
            cur = cur.get(k)
        elif isinstance(cur, list) and isinstance(k, int) and -len(cur) <= k < len(cur):
            cur = cur[k]
        else:
            return default
        if cur is None:
            return default
    return cur


def normalize_number(number):
    """Normalise a user supplied flight number, e.g. ' ir655 ' -> 'IR655'."""
    return "".join((number or "").split()).upper()


class FR24Error(Exception):
    pass


def _http_get(query):
    params = urllib.parse.urlencode(
        {"query": query, "fetchBy": "flight", "page": 1, "limit": 25}
    )
    url = f"{FR24_URL}?{params}"
    req = urllib.request.Request(url, headers=_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise FR24Error(f"HTTP {e.code} from FlightRadar24")
    except Exception as e:  # noqa: BLE001 - surface any network error uniformly
        raise FR24Error(f"network error: {e}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise FR24Error("invalid JSON from FlightRadar24")


def _entries(payload):
    """Pull the list of flight entries out of the FR24 response."""
    data = _dig(payload, "result", "response", "data")
    if data is None:
        data = _dig(payload, "result", "response", "flight", "data")
    return data or []


def _select(entries):
    """Choose the most relevant flight: live first, else next scheduled, else newest."""
    if not entries:
        return None
    now = time.time()

    live = [e for e in entries if _dig(e, "status", "live")]
    if live:
        return live[0]

    def sched_dep(e):
        return _dig(e, "time", "scheduled", "departure")

    upcoming = [
        e
        for e in entries
        if sched_dep(e)
        and sched_dep(e) >= now - 3600
        and not _dig(e, "time", "real", "arrival")
    ]
    if upcoming:
        upcoming.sort(key=sched_dep)
        return upcoming[0]

    return entries[0]


def _airport(node):
    if not node:
        return {"iata": None, "name": None, "city": None, "offset": 0}
    return {
        "iata": _dig(node, "code", "iata"),
        "name": _dig(node, "name"),
        "city": _dig(node, "position", "region", "city"),
        "offset": _dig(node, "timezone", "offset", default=0) or 0,
    }


def _parse(entry, number):
    sched = _dig(entry, "time", "scheduled", default={}) or {}
    real = _dig(entry, "time", "real", default={}) or {}
    est = _dig(entry, "time", "estimated", default={}) or {}

    origin = _airport(_dig(entry, "airport", "origin"))
    dest = _airport(_dig(entry, "airport", "destination"))

    sched_dep = sched.get("departure")
    sched_arr = sched.get("arrival")
    real_dep = real.get("departure")
    real_arr = real.get("arrival")
    est_dep = est.get("departure")
    est_arr = est.get("arrival")

    eff_dep = real_dep or est_dep or sched_dep
    eff_arr = real_arr or est_arr or sched_arr

    dep_delay = (eff_dep - sched_dep) if (eff_dep and sched_dep) else None
    arr_delay = (eff_arr - sched_arr) if (eff_arr and sched_arr) else None

    generic = _dig(entry, "status", "generic", "status", "text")
    status_type = _dig(entry, "status", "generic", "status", "type")
    status_text = _dig(entry, "status", "text")
    live = bool(_dig(entry, "status", "live"))

    arrived = bool(real_arr) or (generic in ("landed",))
    if arrived:
        state = "arrived"
    elif real_dep and not real_arr:
        state = "airborne"
    elif generic in ("departed",):
        state = "departed"
    elif generic in ("canceled", "cancelled"):
        state = "canceled"
    elif generic in ("scheduled", "estimated") or sched_dep:
        state = "scheduled"
    else:
        state = "unknown"

    return {
        "number": _dig(entry, "identification", "number", "default") or number,
        "callsign": _dig(entry, "identification", "callsign"),
        "airline": _dig(entry, "airline", "name"),
        "aircraft": _dig(entry, "aircraft", "model", "text"),
        "registration": _dig(entry, "aircraft", "registration"),
        "origin": origin,
        "destination": dest,
        "sched_dep": sched_dep,
        "sched_arr": sched_arr,
        "real_dep": real_dep,
        "real_arr": real_arr,
        "est_dep": est_dep,
        "est_arr": est_arr,
        "eff_dep": eff_dep,
        "eff_arr": eff_arr,
        "dep_delay": dep_delay,
        "arr_delay": arr_delay,
        "status_text": status_text,
        "status_generic": generic,
        "status_type": status_type,
        "live": live,
        "state": state,
        "arrived": arrived,
        "updated_at": int(time.time()),
        "error": None,
        "demo": DEMO,
    }


# --------------------------------------------------------------------------- #
# Demo / offline mode
# --------------------------------------------------------------------------- #

_DEMO_ROUTES = [
    ({"iata": "IKA", "name": "Tehran Imam Khomeini", "city": "Tehran", "offset": 12600},
     {"iata": "IST", "name": "Istanbul", "city": "Istanbul", "offset": 10800}),
    ({"iata": "DXB", "name": "Dubai Intl", "city": "Dubai", "offset": 14400},
     {"iata": "LHR", "name": "London Heathrow", "city": "London", "offset": 3600}),
    ({"iata": "MHD", "name": "Mashhad", "city": "Mashhad", "offset": 12600},
     {"iata": "THR", "name": "Tehran Mehrabad", "city": "Tehran", "offset": 12600}),
    ({"iata": "JFK", "name": "New York JFK", "city": "New York", "offset": -14400},
     {"iata": "CDG", "name": "Paris Charles de Gaulle", "city": "Paris", "offset": 7200}),
]


def _demo_snapshot(number):
    """Deterministic synthetic flight that also evolves over time so the UI is lively."""
    h = int(hashlib.sha256(number.encode()).hexdigest(), 16)
    route = _DEMO_ROUTES[h % len(_DEMO_ROUTES)]
    origin, dest = route

    now = int(time.time())
    duration = 3600 + (h % 5) * 1800  # 1h - 3h
    # Scheduled departure anchored slightly in the past so flights progress.
    sched_dep = now - 1800 + (h % 3) * 1200
    sched_arr = sched_dep + duration

    # Delay evolves every ~15 minutes; sign varies per flight (early vs late).
    bucket = now // 900
    swing = ((h + bucket) % 7) - 2  # -2 .. 4 (biased toward delay)
    delay = swing * 600  # minutes*... -> up to ~40 min

    eff_dep = sched_dep + delay
    eff_arr = sched_arr + delay

    real_dep = eff_dep if now >= eff_dep else None
    real_arr = eff_arr if now >= eff_arr else None

    if real_arr:
        state, generic = "arrived", "landed"
        status_text = "Landed"
    elif real_dep:
        state, generic = "airborne", "departed"
        status_text = "En Route"
    else:
        state, generic = "scheduled", "scheduled"
        status_text = "Scheduled"

    return {
        "number": number,
        "callsign": number,
        "airline": "Demo Airways",
        "aircraft": "Boeing 737-800",
        "registration": f"EP-{chr(65 + h % 26)}{chr(65 + (h // 26) % 26)}{chr(65 + (h // 7) % 26)}",
        "origin": dict(origin),
        "destination": dict(dest),
        "sched_dep": sched_dep,
        "sched_arr": sched_arr,
        "real_dep": real_dep,
        "real_arr": real_arr,
        "est_dep": eff_dep if not real_dep else None,
        "est_arr": eff_arr if not real_arr else None,
        "eff_dep": eff_dep,
        "eff_arr": eff_arr,
        "dep_delay": delay,
        "arr_delay": delay,
        "status_text": status_text,
        "status_generic": generic,
        "status_type": "arrival" if real_arr else "departure",
        "live": state == "airborne",
        "state": state,
        "arrived": real_arr is not None,
        "updated_at": now,
        "error": None,
        "demo": True,
    }


def get_flight(number):
    """Return a normalised snapshot dict for the given flight number.

    Raises FR24Error on failure (caller decides how to surface it).
    Returns a snapshot with state 'notfound' if the number has no flights.
    """
    number = normalize_number(number)
    if DEMO:
        return _demo_snapshot(number)

    payload = _http_get(number)
    entry = _select(_entries(payload))
    if entry is None:
        return {
            "number": number,
            "state": "notfound",
            "arrived": False,
            "status_text": "No flights found",
            "origin": {"iata": None, "name": None, "city": None, "offset": 0},
            "destination": {"iata": None, "name": None, "city": None, "offset": 0},
            "sched_dep": None, "sched_arr": None,
            "real_dep": None, "real_arr": None,
            "est_dep": None, "est_arr": None,
            "eff_dep": None, "eff_arr": None,
            "dep_delay": None, "arr_delay": None,
            "updated_at": int(time.time()),
            "error": None,
            "demo": False,
        }
    return _parse(entry, number)


if __name__ == "__main__":
    import sys
    num = sys.argv[1] if len(sys.argv) > 1 else "BA123"
    print(json.dumps(get_flight(num), indent=2, ensure_ascii=False))
