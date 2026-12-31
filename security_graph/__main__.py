"""python3 -m security_graph {export,trace,status,rebuild,serve} --db PATH"""
import argparse
import json
import os
import sys

from . import api, query, store, update


def main():
    p = argparse.ArgumentParser(prog="security_graph")
    p.add_argument("command", choices=["export", "trace", "status", "rebuild", "serve"])
    p.add_argument("node", nargs="?", help="node id, for trace")
    p.add_argument("--db", required=True)
    p.add_argument("--project", help="limit export to one project")
    p.add_argument("--port", type=int, default=8765, help="for serve")
    p.add_argument("--static", help="for serve: folder with the frontend's files")
    args = p.parse_args()
    if args.command == "serve":
        try:
            server = api.Server(args.db, args.port, args.static)
        except OSError as e:
            p.error(f"cannot use port {args.port}: {e.strerror}")
        with server:
            print(f"Open {server.url}\nThis link works until the server stops. Press Ctrl+C to stop.", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return
    if not os.path.exists(args.db):
        p.error("no database at that path")
    conn = store.connect(args.db)
    if args.command == "rebuild":
        update.rebuild(conn)
    else:
        update.update(conn)
    if args.command == "export":
        result = query.load_graph(conn, args.project)
    elif args.command == "trace":
        try:
            result = query.trace(conn, args.node)
        except KeyError:
            p.error("no such node")
    else:
        result = query.status(conn)
    json.dump(result, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
