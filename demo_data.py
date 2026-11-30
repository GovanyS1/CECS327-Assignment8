"""Separate synthetic stores for tests and local demonstrations. No live DB writes."""
from bisect import bisect_left
from datetime import datetime, timezone
from engine import Reading


class MemoryStore:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def fetch(self, device, metric, start, end):
        self.calls.append((device.uid, metric, start, end))
        rows = self.data.get((device.uid, metric), [])
        lo = bisect_left(rows, start, key=lambda r: r.time)
        hi = bisect_left(rows, end, key=lambda r: r.time)
        return rows[lo:hi]


def build_demo(now=None, days=31, interval=300, share_age=12*3600):
    now = datetime.now(timezone.utc).timestamp() if now is None else now
    sharing = now-share_age
    iso = datetime.fromtimestamp(sharing, timezone.utc).isoformat()
    config = {"local_house": "A", "max_gap_seconds": interval*2,
              "voltage": 120, "power_factor": 1, "flow_on_lpm": 2,
              "databases": {"A": {"dsn_env": "HOUSE_A_DATABASE_URL"},
                            "B": {"dsn_env": "HOUSE_B_DATABASE_URL"}},
              "devices": []}
    datasets = {"A": {}, "B": {}}
    for house in ("A", "B"):
        for n, kind in enumerate(("fridge", "fridge", "dishwasher"), 1):
            uid = f"demo-{house}-{n}"
            sensors = {"current": {"key": "current", "unit": "A"}}
            if kind == "fridge":
                sensors["moisture"] = {"key": "moisture", "unit": "percent"}
            else:
                sensors["flow"] = {"key": "flow", "unit": "L/min"}
            config["devices"].append({
                "uid": uid, "name": f"{kind.title()} {n}", "house": house,
                "kind": kind, "sensors": sensors, "shared_since": iso,
            })
            for metric in sensors:
                rows = []
                count = int(days*86400/interval)
                for i in range(count):
                    t = now-days*86400+i*interval
                    if metric == "moisture":
                        value = (20 if house == "A" else 30)+n
                    elif metric == "current":
                        value = 2 if house == "A" else 3
                    else:
                        value = 0 if i % 12 < 4 else (6 if house == "A" else 8)
                    rows.append(Reading(t, value))
                datasets[house][(uid, metric)] = rows
                other = "B" if house == "A" else "A"
                datasets[other][(uid, metric)] = [r for r in rows if r.time >= sharing]
    return config, {h: MemoryStore(v) for h, v in datasets.items()}, now
