"""Read and respond to incidents using the operating system's file access policy."""

import argparse
import json
import os
import sqlite3
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import sleep, time
from uuid import UUID

from app.core.operations import READINESS, Operations


def sample(store: Operations, host: str, port: int) -> str:
    started = time()
    connection = HTTPConnection(host, port, timeout=10)
    reason = "SERVICE_UNREACHABLE"
    request_id = None
    try:
        connection.request("GET", "/ready")
        response = connection.getresponse()
        value = json.loads(response.read(4096))
        if isinstance(value, dict):
            code = value.get("reason_code")
            if response.status == 200 and code == "READY" and value.get("status") == "ready":
                reason = code
            elif response.status == 503 and isinstance(code, str) and code in READINESS:
                reason = code
        trace_header = response.getheader("X-Request-ID")
        if trace_header and len(trace_header) == 36:
            request_id = str(UUID(trace_header))
    except (OSError, HTTPException, ValueError):
        pass
    finally:
        connection.close()
    store.probe(reason, request_id, started=started)
    return reason


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=os.environ.get("OPERATIONS_DB") or None)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe")
    listing = commands.add_parser("status")
    listing.add_argument("--after", type=int, default=0)
    watch = commands.add_parser("watch")
    watch.add_argument("--interval", type=int, default=15, choices=range(5, 61), metavar="5–60")
    watch.add_argument("--after", type=int, default=0)
    for name in ("ack", "close"):
        commands.add_parser(name).add_argument("id", type=int)
    args = parser.parse_args()
    if args.db is None:
        parser.error("Configure OPERATIONS_DB or --db")
    store = Operations(args.db)
    try:
        if args.command == "probe":
            print(json.dumps({"readiness": sample(store, args.host, args.port)}))
        elif args.command == "status":
            print(json.dumps(store.inspect(args.after), indent=2))
        elif args.command == "watch":
            cursor = args.after
            while True:
                sample(store, args.host, args.port)
                while events := store.inspect(cursor)["events"]:
                    for event in events:
                        print(json.dumps(event), flush=True)
                    cursor = int(str(events[-1]["id"]))
                sleep(args.interval)
        else:
            if args.command == "close" and sample(store, args.host, args.port) != "READY":
                raise ValueError("a fresh READY probe is required")
            store.respond(args.id, "acknowledged" if args.command == "ack" else "closed")
            print(json.dumps({"incident_id": args.id, "action": args.command}))
    except ValueError as exc:
        parser.exit(1, f"FAILED: {exc}\n")
    except (sqlite3.Error, OSError):
        parser.exit(1, "FAILED: operations store unavailable\n")
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
