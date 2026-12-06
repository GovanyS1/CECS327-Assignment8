import json
import socket
import threading
import unittest
from demo_data import build_demo, MemoryStore
from engine import QueryEngine, QUERIES, INVALID, Reading, cycles, GALLON_LITERS
from server import TCPServer
from client import request, exchange


class SystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config, cls.stores, cls.now = build_demo(now=1800000000)

    def engine(self):
        return QueryEngine(self.config, self.stores)

    def test_local_replica(self):
        w = self.engine().answer(QUERIES[0], self.now)["windows"][0]
        self.assertTrue(w["complete"])
        self.assertEqual(w["result"]["average_percent"], 26.5)
        for d in w["devices"]:
            if d["house"] == "B":
                self.assertEqual([s["reason"] for s in d["sources"]], ["local_replica"])

    def test_peer_history(self):
        w = self.engine().answer(QUERIES[0], self.now)["windows"][1]
        self.assertTrue(w["complete"])
        for d in w["devices"]:
            if d["house"] == "B":
                self.assertEqual([s["reason"] for s in d["sources"]], ["peer_history", "local_replica"])

    def test_missing_replica_fallback(self):
        local = {k: v for k, v in self.stores["A"].data.items() if not k[0].startswith("demo-B")}
        e = QueryEngine(self.config, {"A": MemoryStore(local), "B": self.stores["B"]})
        w = e.answer(QUERIES[0], self.now)["windows"][0]
        self.assertTrue(w["complete"])
        self.assertEqual(w["devices"][-1]["sources"][-1]["reason"], "peer_fallback")

    def test_missing_peer_incomplete(self):
        e = QueryEngine(self.config, {"A": self.stores["A"], "B": MemoryStore({})})
        w = e.answer(QUERIES[2], self.now)["windows"][0]
        self.assertFalse(w["complete"])
        self.assertIsNone(w["result"]["higher_house"])

    def test_invalid_values_do_not_break_coverage(self):
        # A delivered reading with an invalid value (negative current) is excluded
        # from the math and counted, but it still proves the window was delivered.
        data = dict(self.stores["A"].data)
        key = next(k for k in data if k[1] == "current" and k[0].startswith("demo-A"))
        rows = list(data[key])
        bad = range(len(rows) - 6, len(rows), 3)
        for i in bad:
            rows[i] = Reading(rows[i].time, -5.0)
        data[key] = rows
        e = QueryEngine(self.config, {"A": MemoryStore(data), "B": self.stores["B"]})
        w = e.answer(QUERIES[2], self.now)["windows"][0]
        self.assertTrue(w["complete"])
        dev = next(d for d in w["devices"] if d["uid"] == key[0])
        self.assertEqual(dev["invalid_samples"], len(bad))

    def test_electricity(self):
        w = self.engine().answer(QUERIES[2], self.now)["windows"][0]
        self.assertTrue(w["complete"])
        self.assertEqual(w["result"]["higher_house"], "B")
        self.assertAlmostEqual(w["result"]["difference_kwh"], 8.61, places=3)

    def test_water_conversion(self):
        data = [Reading(0, 0), Reading(60, GALLON_LITERS), Reading(120, 0)]
        self.assertEqual(cycles(data, 120, 0.1), [1.0])

    def test_incomplete_cycle(self):
        self.assertEqual(cycles([Reading(0, 5), Reading(60, 0)], 120, 0.1), [])

    def test_tcp(self):
        with TCPServer(("127.0.0.1", 0), self.engine(), self.now) as s:
            t = threading.Thread(target=s.serve_forever, daemon=True)
            t.start()
            try:
                for q in QUERIES:
                    self.assertTrue(request("127.0.0.1", s.server_address[1], q)["ok"])
                self.assertEqual(request("127.0.0.1", s.server_address[1], "invalid")["message"], INVALID)
                with socket.create_connection(s.server_address, timeout=10) as client:
                    with client.makefile("rb") as reader:
                        self.assertTrue(exchange(client, reader, QUERIES[0])["ok"])
                        self.assertEqual(exchange(client, reader, "invalid")["message"], INVALID)
                        self.assertTrue(exchange(client, reader, QUERIES[2])["ok"])
                        # The server rejects invalid queries even if the client check is bypassed.
                        client.sendall(b"invalid\n")
                        self.assertEqual(json.loads(reader.readline())["message"], INVALID)
                        self.assertTrue(exchange(client, reader, QUERIES[1])["ok"])
            finally:
                s.shutdown()
                t.join()

    def test_postgres_query_composes(self):
        # Regression: regex braces in the SQL must not be read as format placeholders.
        from database import PostgresStore
        from engine import devices_from

        class Reached(Exception):
            pass

        def stop():
            raise Reached

        store = PostgresStore({"dsn_env": "UNUSED"})
        store.connect = stop
        device = devices_from(build_demo()[0])[0]
        metric = next(iter(device.sensors))
        with self.assertRaises(Reached):
            store.fetch(device, metric, 0, 1)

if __name__ == "__main__":
    unittest.main()
