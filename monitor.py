"""
Background monitor: every CHECK_INTERVAL seconds it refreshes every tracked
flight, computes delay/early, emits alerts on meaningful changes, and removes
flights once they have arrived.

Standard library only (threading).
"""

import os
import threading
import time

import fr24

CHECK_INTERVAL = int(os.environ.get("FLY_INTERVAL", "900"))  # 15 minutes
# A flight counts as delayed/early once it crosses this threshold (seconds).
SIGNIFICANT = int(os.environ.get("FLY_SIGNIFICANT", "300"))  # 5 minutes
# Only re-alert about a delay change once it moves by at least this much.
RE_ALERT_STEP = int(os.environ.get("FLY_REALERT_STEP", "600"))  # 10 minutes


def _minutes(seconds):
    if seconds is None:
        return None
    return round(seconds / 60)


class Monitor(threading.Thread):
    def __init__(self, store, interval=CHECK_INTERVAL):
        super().__init__(daemon=True)
        self.store = store
        self.interval = interval
        self._stop = threading.Event()
        self._wake = threading.Event()

    def run(self):
        while not self._stop.is_set():
            try:
                self.refresh_all()
            except Exception as e:  # noqa: BLE001 - never let the loop die
                print(f"[monitor] refresh error: {e}")
            # Wait for the interval, but wake early on manual trigger.
            self._wake.wait(self.interval)
            self._wake.clear()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def trigger(self):
        """Ask the loop to refresh now (used by manual refresh / add)."""
        self._wake.set()

    # ------------------------------------------------------------------ #
    def refresh_all(self):
        now = int(time.time())
        for f in self.store.list_flights():
            try:
                self.refresh_one(f)
            except Exception as e:  # noqa: BLE001
                print(f"[monitor] {f['number']}: {e}")
        self.store.set_meta(last_check=now, next_check=now + self.interval)

    def refresh_one(self, flight):
        number = flight["number"]
        prev = flight.get("snapshot") or {}
        last_alert = flight.get("last_alert_arr_delay")

        try:
            snap = fr24.get_flight(number)
        except fr24.FR24Error as e:
            # Keep the previous snapshot but record the error so the UI can show it.
            snap = dict(prev) if prev else {"number": number, "state": "error"}
            snap["error"] = str(e)
            snap["updated_at"] = int(time.time())
            self.store.update_snapshot(number, snap)
            return

        self._diff_alerts(number, prev, snap, last_alert)

        if snap.get("arrived"):
            self.store.update_snapshot(number, snap)
            self.store.add_alert(
                number,
                "arrived",
                f"پرواز {number} به مقصد {snap.get('destination', {}).get('iata') or ''} نشست و از لیست حذف شد.",
                _minutes(snap.get("arr_delay")),
            )
            self.store.archive_flight(number)
        else:
            self.store.update_snapshot(number, snap)

    def _diff_alerts(self, number, prev, snap, last_alert):
        prev_state = prev.get("state")
        state = snap.get("state")
        arr_delay = snap.get("arr_delay")
        dep_delay = snap.get("dep_delay")

        if snap.get("state") == "notfound":
            if prev_state != "notfound":
                self.store.add_alert(
                    number, "warn", f"برای پرواز {number} اطلاعاتی یافت نشد.", None
                )
            return

        # Departure transition.
        if state in ("airborne", "departed") and prev_state in (None, "scheduled", "unknown"):
            self.store.add_alert(
                number,
                "departed",
                self._delay_phrase(number, dep_delay, "بلند شد"),
                _minutes(dep_delay),
            )

        # Significant arrival-delay change (debounced by RE_ALERT_STEP).
        if arr_delay is not None and abs(arr_delay) >= SIGNIFICANT:
            if last_alert is None or abs(arr_delay - last_alert) >= RE_ALERT_STEP:
                atype = "delay" if arr_delay > 0 else "early"
                self.store.update_snapshot(number, snap, last_alert_arr_delay=arr_delay)
                self.store.add_alert(
                    number,
                    atype,
                    self._delay_phrase(number, arr_delay, "تخمین رسیدن"),
                    _minutes(arr_delay),
                )

    @staticmethod
    def _delay_phrase(number, delay_seconds, prefix):
        if delay_seconds is None:
            return f"پرواز {number} {prefix}."
        m = abs(round(delay_seconds / 60))
        if delay_seconds >= SIGNIFICANT:
            return f"پرواز {number} {prefix} — با {m} دقیقه تاخیر."
        if delay_seconds <= -SIGNIFICANT:
            return f"پرواز {number} {prefix} — با {m} دقیقه تعجیل (زودتر)."
        return f"پرواز {number} {prefix} — سر وقت."
