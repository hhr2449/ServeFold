"""Read-only local Explorer over completed comparison indexes."""
import argparse
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sqlite3
from urllib.parse import parse_qs, urlsplit

from api18 import load
from compare20 import EVENT_ORDER, attempt_filter, request_detail

STATIC = Path(__file__).with_name("explorer")
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/explorer.js": ("explorer.js", "application/javascript")}
PAGE = 30


def folders(paths):
    items = []
    for path in paths:
        path = Path(path).resolve()
        if (path/"study.json").exists():
            candidates = [path/"control/alternate-diff", path/"control/same-diff"]
        else:
            candidates = [path]
        for folder in candidates:
            if not (folder/"comparison.json").exists() or not (folder/"evidence.sqlite").exists():
                raise ValueError(f"{folder}: use a completed comparison or a study with controls")
            items.append(folder)
    return items


def summary(path):
    info = load(path/"comparison.json")
    for item in info["runs"]:
        item["label"] = Path(item.pop("path")).name
    info["name"] = path.name
    return info


def as_int(params, key, default=0):
    value = int(params.get(key, default))
    if not 0 <= value < 2**63:
        raise ValueError(f"invalid {key}")
    return value


def query(db, endpoint, params):
    if endpoint == "/api/request":
        return request_detail(db, as_int(params, "id"), as_int(params, "attempt"))
    if endpoint == "/api/list":
        conditions, values = [], []
        if params.get("crossing"):
            conditions.append("crossing=?")
            values.append(params["crossing"])
        if "after" in params:
            conditions.append("(id,attempt) > (?,?)")
            values += [as_int(params, "after"), as_int(params, "attempt")]
        if "id" in params:
            conditions.append("id=?")
            values.append(as_int(params, "id"))
            if "focus_attempt" in params:
                conditions.append("attempt=?")
                values.append(as_int(params, "focus_attempt"))
        sql = "SELECT * FROM impact"
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY id,attempt LIMIT ?"
        rows = db.execute(sql, [*values, PAGE+1]).fetchall()
        return {"rows": [dict(r) for r in rows[:PAGE]], "more": len(rows)>PAGE}
    if endpoint == "/api/events":
        filters, args = ["side=?"], [as_int(params, "side")]
        for k in ("id", "kind"):
            if k in params:
                filters.append(k+"=?")
                args.append(as_int(params, k) if k=="id" else params[k])
        if "attempt" in params:
            if "id" not in params:
                raise ValueError("an event attempt needs a request ID")
            attempt=as_int(params,"attempt")
            filters.append(attempt_filter(db,args[0],as_int(params,"id"),attempt))
            args.append(attempt)
        if "from" in params:
            filters.append("time_ns>=?")
            args.append(as_int(params, "from"))
        sql = ("SELECT * FROM events WHERE " + " AND ".join(filters)
               + f" ORDER BY {EVENT_ORDER} LIMIT 101 OFFSET ?")
        rows = db.execute(sql, [*args, as_int(params, "offset")]).fetchall()
        return {"rows":[dict(r) for r in rows[:100]], "more":len(rows)>100}
    raise ValueError("unknown Explorer query")


class Handler(BaseHTTPRequestHandler):
    def headers_for(self, mime, length, name=None):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'")
        if name:
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()

    def send_json(self, result):
        data = json.dumps(result, allow_nan=False).encode()
        self.headers_for("application/json", len(data))
        self.wfile.write(data)

    def do_GET(self):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.send_error(403)
            return
        url = urlsplit(self.path)
        if url.path in ASSETS:
            name, mime = ASSETS[url.path]
            data = (STATIC/name).read_bytes()
            self.headers_for(mime + "; charset=utf-8", len(data))
            self.wfile.write(data)
            return
        if url.path == "/api/runs":
            return self.send_json(dict(runs=self.server.summaries, bundle=bool(self.server.bundle),
                                       device=self.server.device))
        params = {k:v[0] for k,v in parse_qs(url.query).items()}
        try:
            run = as_int(params, "run")
            if run >= len(self.server.folders):
                raise ValueError("unknown comparison")
            path = self.server.folders[run]
            download = {"/impact.csv": (path/"impact.csv", "text/csv", "impact.csv"),
                        "/bundle.zip": (self.server.bundle, "application/zip", "study.zip")}
            if url.path in download:
                source, mime, name = download[url.path]
                if source is None:
                    self.send_error(404)
                    return
                with source.open("rb") as f:
                    self.headers_for(mime, source.stat().st_size, name)
                    shutil.copyfileobj(f, self.wfile, 65536)
                return
            if url.path not in {"/api/request", "/api/list", "/api/events"}:
                self.send_error(404)
                return
            uri = (path/"evidence.sqlite").as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                db.row_factory = sqlite3.Row
                self.send_json(query(db, url.path, params))
        except (ValueError, sqlite3.Error):
            self.send_error(400, "Invalid comparison query")

    def log_message(self, fmt, *args):
        pass


def server(paths, port=8765, bundle=None, device=None):
    sources = folders(paths)
    reports = [summary(path) for path in sources]
    if bundle and (not bundle.is_file() or bundle.suffix != ".zip"):
        raise ValueError("--bundle requires an existing local export ZIP")
    calibration = load(device) if device else None
    if calibration is not None and (calibration.get("schema_version") != "1.0" or
                                    not {"cases", "decisions", "scope"} <= calibration.keys()):
        raise ValueError("--device requires a processed device.json from servefold device")
    app = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    app.folders, app.summaries = sources, reports
    app.bundle, app.device = bundle, calibration
    return app


def cli(argv):
    parser = argparse.ArgumentParser(prog="servefold explore", description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="comparisons or studies with controls")
    parser.add_argument("--port", type=int, default=8765, help="0 chooses a free loopback port")
    parser.add_argument("--bundle", type=Path, help="offer a previously exported replay ZIP")
    parser.add_argument("--device", type=Path, help="optional processed device report JSON")
    args = parser.parse_args(argv)
    try:
        if not 0 <= args.port <= 65535:
            raise ValueError("port must be in 0..65535")
        with server(**vars(args)) as app:
            print(f"http://127.0.0.1:{app.server_port}/", flush=True)
            app.serve_forever()
    except KeyboardInterrupt:
        return
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
