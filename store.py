"""
Tiny thread-safe JSON-backed store for tracked flights, snapshots, alerts and
history. Standard library only.

Data shape (persisted to data.json):
{
  "flights": { "IR655": {"number","added_at","note","snapshot":{...},
                          "last_alert_arr_delay": int|null} },
  "alerts":  [ {"id","ts","number","type","message","minutes"} ],
  "history": [ snapshot, ... ],          # flights that have arrived & left the board
  "meta":    {"last_check","next_check"}
}
"""

import json
import os
import threading
import time

DATA_FILE = os.environ.get(
    "FLY_DATA_FILE", os.path.join(os.path.dirname(__file__), "data.json")
)

MAX_ALERTS = 200
MAX_HISTORY = 50


class Store:
    def __init__(self, path=DATA_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._data = {"flights": {}, "alerts": [], "history": [], "meta": {}}
        self._alert_seq = 0
        self._load()

    # --- persistence ---------------------------------------------------- #
    def _load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self._data = json.load(f)
            except (json.JSONDecodeError, OSError):
                pass
        self._data.setdefault("flights", {})
        self._data.setdefault("alerts", [])
        self._data.setdefault("history", [])
        self._data.setdefault("meta", {})
        if self._data["alerts"]:
            self._alert_seq = max(a.get("id", 0) for a in self._data["alerts"])

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    # --- flights -------------------------------------------------------- #
    def list_flights(self):
        with self._lock:
            return [dict(v) for v in self._data["flights"].values()]

    def get_flight(self, number):
        with self._lock:
            f = self._data["flights"].get(number)
            return dict(f) if f else None

    def add_flight(self, number, note=""):
        with self._lock:
            if number in self._data["flights"]:
                return False
            self._data["flights"][number] = {
                "number": number,
                "added_at": int(time.time()),
                "note": note,
                "snapshot": None,
                "last_alert_arr_delay": None,
            }
            self._save()
            return True

    def remove_flight(self, number):
        with self._lock:
            existed = self._data["flights"].pop(number, None) is not None
            if existed:
                self._save()
            return existed

    def update_snapshot(self, number, snapshot, last_alert_arr_delay=None):
        with self._lock:
            f = self._data["flights"].get(number)
            if not f:
                return
            f["snapshot"] = snapshot
            if last_alert_arr_delay is not None:
                f["last_alert_arr_delay"] = last_alert_arr_delay
            self._save()

    def archive_flight(self, number):
        """Move an arrived flight off the active board into history."""
        with self._lock:
            f = self._data["flights"].pop(number, None)
            if f and f.get("snapshot"):
                self._data["history"].insert(0, f["snapshot"])
                del self._data["history"][MAX_HISTORY:]
            self._save()

    # --- alerts --------------------------------------------------------- #
    def add_alert(self, number, atype, message, minutes=None):
        with self._lock:
            self._alert_seq += 1
            alert = {
                "id": self._alert_seq,
                "ts": int(time.time()),
                "number": number,
                "type": atype,
                "message": message,
                "minutes": minutes,
            }
            self._data["alerts"].insert(0, alert)
            del self._data["alerts"][MAX_ALERTS:]
            self._save()
            return alert

    def clear_alerts(self):
        with self._lock:
            self._data["alerts"] = []
            self._save()

    # --- meta ----------------------------------------------------------- #
    def set_meta(self, **kw):
        with self._lock:
            self._data["meta"].update(kw)
            self._save()

    def snapshot_all(self):
        """Full state for the API."""
        with self._lock:
            return {
                "flights": [dict(v) for v in self._data["flights"].values()],
                "alerts": list(self._data["alerts"]),
                "history": list(self._data["history"]),
                "meta": dict(self._data["meta"]),
            }
