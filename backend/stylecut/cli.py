"""Command line entry point: `stylecut-backend serve` or run a single job."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .server import JobManager, default_root, serve


def main(argv=None):
    ap = argparse.ArgumentParser(prog="stylecut-backend")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the local job server")
    s.add_argument("--root", type=Path, default=None, help="StyleCut root (default ~/StyleCut or $STYLECUT_ROOT)")
    s.add_argument("--port", type=int, default=47820)
    s.add_argument("--no-file-queue", action="store_true")
    r = sub.add_parser("run", help="run one job synchronously and print the result")
    r.add_argument("type")
    r.add_argument("params", help="JSON object or @file.json")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.cmd == "serve":
        httpd, _, _ = serve(args.root or default_root(), args.port, file_queue=not args.no_file_queue)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    params = json.loads(Path(args.params[1:]).read_text() if args.params.startswith("@") else args.params)
    m = JobManager(workers=1)
    j = m.wait(m.submit(args.type, params), timeout=3600)
    json.dump(j, sys.stdout, indent=2, default=str)
    print()
    return 0 if j["state"] == "succeeded" else 1


if __name__ == "__main__":
    sys.exit(main())
