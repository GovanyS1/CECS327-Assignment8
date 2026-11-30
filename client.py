"""Interactive TCP client. Accepts the three exact assignment questions."""
import argparse
import ipaddress
import json
import socket
from engine import QUERIES, INVALID


def get_ip():
    while True:
        ip = input("Server IPv4 address: ").strip()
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


def exchange(client, reader, query):
    if query not in QUERIES:
        return {"ok": False, "message": INVALID}
    client.sendall((query + "\n").encode("utf-8"))
    data = reader.readline(2_000_001)
    if not data:
        raise ConnectionError("Server disconnected.")
    if not data.endswith(b"\n") or len(data) > 2_000_000:
        raise ValueError("Invalid server response")
    return json.loads(data)


def request(host, port, query):
    if query not in QUERIES:
        return {"ok": False, "message": INVALID}
    with socket.create_connection((host, port), timeout=10) as sock:
        sock.settimeout(300)
        with sock.makefile("rb") as f:
            return exchange(sock, f, query)


def show(response):
    if not response["ok"]:
        print(response["message"])
        return
    print(f"\nMode: {response['mode']} | As of {response['as_of_pst']} PST")
    for w in response["windows"]:
        print(f"\n{w['period']} ({w['from_pst']} to {w['to_pst']})")
        print("Coverage:", "complete within configured tolerance" if w["complete"] else "INCOMPLETE; provisional result")
        for key, val in w["result"].items():
            print(f"  {key.replace('_', ' ')}: {val if val is not None else 'unavailable'}")
        for d in w["devices"]:
            sources = "; ".join(f"DB {s['database']}: {s['reason']} ({s['samples']} samples)"
                                + (f" [{s['error']}]" if "error" in s else "")
                                for s in d["sources"])
            print(f"  House {d['house']} / {d['device']} [{d['uid']}]: {d['samples']} samples; {sources}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.add_argument("--query", help="One exact question, for noninteractive use")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        p.error("Port must be a number from 1 to 65535.")
    if args.query is not None:
        response = request(args.host or "127.0.0.1", args.port or 4916, args.query)
        print(json.dumps(response, indent=2)) if args.json else show(response)
        return
    try:
        ip = args.host or get_ip()
        port = args.port or get_port()
        with socket.create_connection((ip, port), timeout=10) as client:
            client.settimeout(300)
            print(f"Connected to {ip}:{port}.")
            print("Supported queries (copy the exact text):")
            for q in QUERIES:
                print(q)
            print("Type /quit to disconnect.")
            with client.makefile("rb") as reader:
                while True:
                    query = input("\nQuery: ")
                    if query.strip().lower() == "/quit":
                        break
                    show(exchange(client, reader, query))
    except (EOFError, KeyboardInterrupt):
        pass
    except (OSError, ValueError) as exc:
        print(f"Connection error: {exc}")
    print("Client finished.")


if __name__ == "__main__":
    main()
