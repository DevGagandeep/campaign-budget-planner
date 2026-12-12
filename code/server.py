from __future__ import annotations

import argparse
import csv
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
UI_ROOT = ROOT / "ui"
OUTPUT = ROOT / "output.csv"


def read_plans() -> list[dict[str, str]]:
    if not OUTPUT.is_file():
        raise FileNotFoundError("output.csv is missing. Run `python code/main.py` first.")
    with OUTPUT.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class Handler(BaseHTTPRequestHandler):
    server_version = "CampaignBudgetPlanner/1.0"

    def send_json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/health":
            self.send_json(200, {"status": "ok", "output_available": OUTPUT.is_file()})
            return
        if path == "/api/plans" or path.startswith("/api/plans/"):
            try:
                plans = read_plans()
            except FileNotFoundError as error:
                self.send_json(503, {"error": str(error)})
                return
            if path == "/api/plans":
                self.send_json(200, {"plans": plans, "count": len(plans)})
                return
            case_id = unquote(path.removeprefix("/api/plans/")).strip("/")
            plan = next((row for row in plans if row.get("case_id") == case_id), None)
            self.send_json(200 if plan else 404, plan or {"error": "Plan not found"})
            return
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/ui/")
            self.end_headers()
            return
        if not path.startswith("/ui/"):
            self.send_error(404)
            return
        relative = unquote(path[len("/ui/"):]) or "index.html"
        target = (UI_ROOT / relative).resolve()
        if not target.is_relative_to(UI_ROOT) or not target.is_file():
            self.send_error(404)
            return
        body = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript",):
            content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.address_string()} - {format % args}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the local campaign planner UI and output CSV API")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (defaults to loopback only)")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Campaign Budget Planner UI: http://{args.host}:{args.port}/ui/")
    print(f"API: http://{args.host}:{args.port}/api/plans")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping local server.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
