"""TCP server for Assignment 8. Accepts multiple newline-delimited queries per connection."""
import argparse
import ipaddress
import json
import socketserver
from database import PostgresStore
from engine import QueryEngine, load_config, INVALID


def get_ip():
    while True:
        ip = input("Server bind IPv4 address (0.0.0.0 for all interfaces): ").strip()
        try:
            ipaddress.IPv4Address(ip)
            return ip
        except ValueError:
            print("Error: Invalid IP address.")


def get_port():
    while True:
        try:
            port = int(input("Server TCP port (1-65535): "))
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass
        print("Error: Port must be a number from 1 to 65535.")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(600)
        print("Client connected:", self.client_address, flush=True)
        try:
            while True:
                raw = self.rfile.readline(4097)
                if not raw:
                    break
                oversized = len(raw) > 4096 or not raw.endswith(b"\n")
                if oversized:
                    response = {"ok": False, "message": INVALID}
                else:
                    try:
                        query = raw.decode("utf-8").rstrip("\r\n")
                        response = self.server.engine.answer(query, self.server.demo_now)
                    except UnicodeError:
                        response = {"ok": False, "message": INVALID}
                response["mode"] = "synthetic demo" if self.server.demo_now is not None else "live"
                self.wfile.write((json.dumps(response, allow_nan=False) + "\n").encode("utf-8"))
                if oversized:
                    break
        except (TimeoutError, OSError):
            pass
        finally:
            print("Client disconnected:", self.client_address, flush=True)


class TCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, engine, demo_now=None):
        self.engine, self.demo_now = engine, demo_now
        super().__init__(address, Handler)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default="config.local.json")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.add_argument("--demo", action="store_true")
    args = p.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        p.error("Port must be a number from 1 to 65535.")
    if args.demo:
        from demo_data import build_demo
        config, stores, now = build_demo()
    else:
        config = load_config(args.config)
        stores = {h: PostgresStore(s) for h, s in config["databases"].items()}
        now = None
        # Fail early when a credential is missing or a connection cannot open.
        import os
        for house, store in stores.items():
            if not os.environ.get(store.env):
                p.error(f"Set {store.env} for House {house}")
        for house, store in stores.items():
            try:
                with store.connect() as conn, conn.cursor() as cur:
                    cur.execute("SELECT 1")
            except Exception as exc:
                p.error(f"House {house} database connection failed: {type(exc).__name__}")
    host = args.host or ("127.0.0.1" if args.demo else get_ip())
    port = args.port or (4916 if args.demo else get_port())
    with TCPServer((host, port), QueryEngine(config, stores), now) as server:
        print(f"Listening on {host}:{port} ({'synthetic demo' if args.demo else 'live'})", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
