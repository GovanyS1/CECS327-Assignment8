"""Query planning and calculations for a two-house IoT system."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
from statistics import fmean

UTC = timezone.utc
PST = timezone(timedelta(hours=-8), "PST")
QUERIES = (
    "What is the average moisture inside our kitchen fridges in the past hours, week and month?",
    "What is the average water consumption per cycle across our smart dishwashers in the past hour, week and month?",
    "Which house consumed more electricity in the past 24 hours, and by how much?",
)
INVALID = "Sorry, this query cannot be processed. Please try one of the supported queries."
GALLON_LITERS = 3.785411784


@dataclass(frozen=True)
class Device:
    uid: str
    name: str
    house: str
    kind: str
    sensors: dict
    shared_since: float | None = None


@dataclass(frozen=True)
class Reading:
    time: float
    value: float


def epoch(value):
    if not isinstance(value, str):
        raise ValueError("Share timestamps must be ISO 8601 strings with a time zone")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Share timestamps must include a time zone")
    return dt.timestamp()


def pst(value):
    return datetime.fromtimestamp(value, PST).isoformat(timespec="seconds")


def load_config(path):
    with open(path, encoding="utf-8") as f:
        config = json.load(f)
    return validate_config(config)


def validate_config(config):
    if config.get("local_house") not in ("A", "B"):
        raise ValueError("local_house must be A or B")
    if set(config.get("databases", {})) != {"A", "B"}:
        raise ValueError("Configure two distinct house databases")
    if config["databases"]["A"]["dsn_env"] == config["databases"]["B"]["dsn_env"]:
        raise ValueError("Use separate database connection variables")
    for k in ("max_gap_seconds", "voltage", "power_factor", "flow_on_lpm"):
        value = config[k]
        if not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{k} must be positive and finite")
    if config["power_factor"] > 1:
        raise ValueError("power_factor cannot exceed 1")
    for d in config["devices"]:
        if not d["uid"] or not d["name"] or d["house"] not in ("A", "B"):
            raise ValueError("Each device must have a UID, name and house")
        required = {"fridge": {"moisture", "current"}, "dishwasher": {"flow", "current"}}
        if d["kind"] not in required or not required[d["kind"]] <= set(d["sensors"]):
            raise ValueError("Invalid device type or required sensor missing")
        for metric, sensor in d["sensors"].items():
            if not sensor.get("key") or sensor["unit"] not in {
                "moisture": {"percent", "fraction"},
                "current": {"A", "mA"},
                "flow": {"L/min", "gal/min"},
            }.get(metric, set()):
                raise ValueError(f"Invalid sensor mapping: {d['name']} / {metric}")
        if d.get("shared_since") is not None:
            epoch(d["shared_since"])
    ids = [d["uid"] for d in config["devices"]]
    if len(set(ids)) != len(ids):
        raise ValueError("Device UIDs must be unique across houses")
    for house in ("A", "B"):
        kinds = {d["kind"] for d in config["devices"] if d["house"] == house}
        if kinds != {"fridge", "dishwasher"}:
            raise ValueError(f"House {house} needs fridge and dishwasher metadata")
    return config


def devices_from(config):
    return [
        Device(d["uid"], d["name"], d["house"], d["kind"], d["sensors"],
               epoch(d["shared_since"]) if d.get("shared_since") else None)
        for d in config["devices"]
    ]


def canonical(readings, metric, unit):
    factors = {"percent": 1, "fraction": 100, "A": 1, "mA": .001,
               "L/min": 1, "gal/min": GALLON_LITERS}
    out = []
    for r in readings:
        v = r.value * factors[unit]
        if math.isfinite(r.time) and math.isfinite(v) and v >= 0:
            if metric != "moisture" or v <= 100:
                out.append(Reading(r.time, v))
    return combine(out)


def combine(*groups):
    # Later groups win when the same device timestamp is repeated.
    return [Reading(t, v) for t, v in sorted(
        {r.time: r.value for group in groups for r in group}.items()
    )]


def covered(times, start, end, gap):
    """True when received timestamps span the window with no gap above `gap`.

    Coverage asks whether the data was delivered, so it uses every received
    timestamp, including readings later rejected as invalid values.
    """
    if not times:
        return False
    return (
        times[0] - start <= gap
        and end - times[-1] <= gap
        and all(b - a <= gap for a, b in zip(times, times[1:]))
    )


def integrate(readings, gap):
    # Left-hand sample hold between consecutive observed timestamps.
    return sum(a.value * (b.time - a.time)
               for a, b in zip(readings, readings[1:])
               if 0 < b.time - a.time <= gap)


def cycles(readings, gap, threshold):
    """Count flow episodes only when an off sample precedes and follows them."""
    volumes = []
    saw_off = False
    active_volume = None
    for i, r in enumerate(readings):
        if i and r.time - readings[i-1].time > gap:
            saw_off, active_volume = False, None
        if r.value <= threshold:
            if active_volume is not None:
                volumes.append(active_volume / 60 / GALLON_LITERS)
            active_volume, saw_off = None, True
        elif saw_off:
            if active_volume is None:
                active_volume = 0.0
            if i+1 < len(readings):
                dt = readings[i+1].time - r.time
                if 0 < dt <= gap:
                    active_volume += r.value * dt
                else:
                    saw_off, active_volume = False, None
    return volumes


class QueryEngine:
    def __init__(self, config, stores):
        self.config = validate_config(config)
        self.devices = devices_from(config)
        self.stores = stores
        self.local = config["local_house"]
        self.gap = config["max_gap_seconds"]

    def read(self, d, metric, start, end):
        groups, received, trace = [], set(), []
        unit = d.sensors[metric]["unit"]

        def fetch(house, lo, hi, reason):
            entry = {"database": house, "reason": reason, "from_pst": pst(lo),
                     "to_pst": pst(hi)}
            try:
                data = [r for r in self.stores[house].fetch(d, metric, lo, hi)
                        if lo <= r.time < hi]
                rows = canonical(data, metric, unit)
                times = sorted({r.time for r in data if math.isfinite(r.time)})
                entry["samples"] = len(rows)
                entry["invalid_samples"] = max(len(times) - len(rows), 0)
                entry["covered"] = covered(times, lo, hi, self.gap)
            except Exception as exc:
                # Avoid exposing connection strings or credentials to the client.
                rows, times = [], []
                entry.update(samples=0, invalid_samples=0, covered=False,
                             error=type(exc).__name__)
            trace.append(entry)
            groups.append(rows)
            received.update(times)
            return times

        if d.house == self.local:
            fetch(self.local, start, end, "local_owner")
        elif d.shared_since is None or end <= d.shared_since:
            fetch(d.house, start, end, "peer_history_or_unshared")
        else:
            if start < d.shared_since:
                fetch(d.house, start, d.shared_since, "peer_history")
            lo = max(start, d.shared_since)
            if not covered(fetch(self.local, lo, end, "local_replica"), lo, end, self.gap):
                fetch(d.house, lo, end, "peer_fallback")
        rows = combine(*groups)
        return rows, {
            "house": d.house, "device": d.name, "uid": d.uid,
            "samples": len(rows), "invalid_samples": max(len(received) - len(rows), 0),
            "covered": covered(sorted(received), start, end, self.gap),
            "sources": trace,
        }

    def window(self, metric, start, end):
        kind = {"moisture": "fridge", "flow": "dishwasher", "current": None}[metric]
        stats, audit = [], []
        for d in self.devices:
            if kind is not None and d.kind != kind:
                continue
            readings, trace = self.read(d, metric, start, end)
            audit.append(trace)
            if metric == "moisture":
                result = fmean(r.value for r in readings) if readings else None
            elif metric == "flow":
                result = cycles(readings, self.gap, self.config["flow_on_lpm"])
            else:
                result = (integrate(readings, self.gap) * self.config["voltage"]
                          * self.config["power_factor"] / 3_600_000
                          if len(readings) >= 2 else None)
                if result is None:
                    trace["covered"] = False
            stats.append((d, result))
        complete = bool(audit) and all(a["covered"] for a in audit)
        if metric == "moisture":
            means = [v for _, v in stats if v is not None]
            result = {"average_percent": round(fmean(means), 3) if means else None,
                      "fridges_with_readings": len(means)}
        elif metric == "flow":
            vols = [v for _, values in stats for v in values]
            result = {"average_us_gallons_per_cycle": round(fmean(vols), 3) if vols else None,
                      "completed_cycles": len(vols),
                      "note": "Only flow episodes with observed start and end are counted."}
        else:
            totals = {}
            for h in ("A", "B"):
                readings = [v for d, v in stats if d.house == h and v is not None]
                totals[h] = sum(readings) if readings else None
            a, b = totals["A"], totals["B"]
            difference = abs(a-b) if a is not None and b is not None else None
            higher = ("A" if a > b else "B" if b > a else "tie") if difference is not None else None
            result = {
                "house_a_kwh": round(a, 4) if a is not None else None,
                "house_b_kwh": round(b, 4) if b is not None else None,
                "difference_kwh": round(difference, 4) if difference is not None else None,
                "higher_house": higher if complete else None,
                "note": "Estimated energy of monitored appliances only. An incomplete window is provisional.",
            }
        return {"from_pst": pst(start), "to_pst": pst(end), "complete": complete,
                "result": result, "devices": audit}

    def answer(self, query, now=None):
        if query not in QUERIES:
            return {"ok": False, "message": INVALID}
        now = datetime.now(UTC).timestamp() if now is None else now
        metric = ("moisture", "flow", "current")[QUERIES.index(query)]
        windows = [("past 24 hours", 86400)] if metric == "current" else [
            ("past hour", 3600), ("past week", 7*86400), ("past month (30 days)", 30*86400)
        ]
        return {"ok": True, "query": query, "as_of_pst": pst(now),
                "windows": [{"period": label, **self.window(metric, now-seconds, now)}
                            for label, seconds in windows]}
