"""Serve the Avian Visitors collage over a Bird Alert worker's committed Nano detections."""
import argparse
from contextlib import closing
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit


HERE = Path(__file__).resolve().parent
AVIAN = HERE.parent / "avian"
WINDOWS = {1, 12, 24, 168, 1000000}
EVENTS = """WITH events AS (
    SELECT d.id, d.scientific_name AS sci, d.species AS com, d.score,
           a.capture_time + d.start_s AS heard
    FROM detections d JOIN analyses a ON a.id = d.analysis_id
    WHERE a.profile = :profile AND a.error IS NULL AND a.retry_at IS NULL
      AND a.source LIKE 'audio/%' AND a.capture_time IS NOT NULL
      AND a.capture_time + d.start_s BETWEEN :since AND :now
) """
GROUPED = EVENTS + """, ranked AS (
    SELECT *, count(*) OVER (PARTITION BY sci) AS n,
           row_number() OVER (PARTITION BY sci ORDER BY heard DESC, id DESC) AS rank
    FROM events
) SELECT sci, com, n, id, score, heard FROM ranked WHERE rank=1 ORDER BY n DESC, sci"""


def slug(scientific):
    return re.sub("[^a-z0-9]+", "-", scientific.lower()).strip("-")


def window(hours, profile):
    now = time.time()
    return dict(profile=profile, now=now, since=0 if hours == 1000000 else now - hours * 3600)


class Station:
    def __init__(self, root, worker, art):
        self.root = root.resolve()
        self.database_uri = (self.root / "birdnet.sqlite3").as_uri() + "?mode=ro"
        self.worker = worker
        self.tables = art if art else AVIAN / "frontend"
        self.images = (art / "illustrations") if art else AVIAN / "assets/illustrations"
        dims = json.loads((self.tables / "dims.json").read_bytes())
        masks = json.loads((self.tables / "masks.json").read_bytes())
        if not dims or dims.keys() != masks.keys():
            raise ValueError("Artwork dimensions and silhouettes must describe the same poses")
        for pose in dims:
            if not re.fullmatch("[a-z0-9-]+", pose) or not (self.images / (pose + ".png")).is_file():
                raise ValueError("Missing or invalid artwork for " + pose)
        self.species = {pose for pose in dims if not pose.endswith("-2")}
        self.poses = set(dims)

    def connect(self):
        db = sqlite3.connect(self.database_uri, uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def recent(self, hours):
        with closing(self.connect()) as db:
            rows = db.execute(GROUPED, window(hours, self.worker.PROFILE))
            return [dict(row, art=slug(row["sci"]) in self.species) for row in rows]

    def history(self, sci, hours):
        with closing(self.connect()) as db:
            rows = db.execute(EVENTS + """SELECT id, heard, score FROM events WHERE sci=:sci
                ORDER BY heard DESC,id DESC LIMIT 100""", dict(window(hours, self.worker.PROFILE), sci=sci))
            return [dict(row) for row in rows]

    def recording(self, detection):
        with closing(self.connect()) as db:
            eligible = db.execute(EVENTS + "SELECT id FROM events WHERE id=:id",
                                  dict(window(1000000, self.worker.PROFILE), id=detection)).fetchone()
            if eligible is None:
                raise FileNotFoundError()
            with TemporaryDirectory() as temp:
                target = Path(temp) / "call.wav"
                self.worker.clip(db, self.root, SimpleNamespace(id=detection, output=target, peak=False))
                return target.read_bytes()


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, station, **kwargs):
        self.station = station
        super().__init__(*args, **kwargs)

    def send_bytes(self, content, mime, *, media=False, static=False):
        start, end = 0, len(content) - 1
        status = 200
        if media and "Range" in self.headers:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers["Range"])
            if match and any(match.groups()):
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = min(int(last), end) if last else end
                else:
                    start = max(0, len(content) - int(last))
            if not match or not any(match.groups()) or start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(content)}")
                self.end_headers()
                return
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "private, max-age=300" if static else "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if media:
            self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(content)}")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content[start:end + 1])

    def static(self, path):
        self.send_bytes(path.read_bytes(), mimetypes.guess_type(path.name)[0] or "application/octet-stream", static=True)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.route()
        except (FileNotFoundError, IsADirectoryError):
            self.send_error(404)
        except (ConnectionResetError, BrokenPipeError):
            pass
        except (sqlite3.Error, OSError, ValueError) as exc:
            logging.warning("Station request failed: %s", exc)
            self.send_error(503, "Recording or station data unavailable")

    def route(self):
        url = urlsplit(self.path)
        path = url.path
        query = parse_qs(url.query)
        if path in ("/api/recent", "/api/history"):
            requested = query.get("hours", ["24"])[0]
            if requested not in {str(n) for n in WINDOWS}:
                return self.send_error(400)
            hours = int(requested)
            result = (self.station.recent(hours) if path == "/api/recent" else
                      self.station.history(query.get("sci", [""])[0], hours))
            return self.send_bytes(json.dumps(result).encode(), "application/json")
        recording = re.fullmatch(r"/calls/([1-9][0-9]{0,17})\.wav", path)
        if recording:
            return self.send_bytes(self.station.recording(int(recording[1])), "audio/wav", media=True)
        if path in ("/", "/index.html"):
            return self.static(HERE / "index.html")
        if path in ("/station.js", "/station.css"):
            return self.static(HERE / path[1:])
        if path in ("/dims.json", "/masks.json"):
            return self.static(self.station.tables / path[1:])
        art = re.fullmatch(r"/illustrations/([a-z0-9-]+)\.png", path)
        if art and art[1] in self.station.poses:
            return self.static(self.station.images / (art[1] + ".png"))
        if path in ("/apt.js", "/styles.css", "/nest.webp", "/grain.png", "/fonts/Caveat.ttf"):
            return self.static(AVIAN / "frontend" / path[1:])
        self.send_error(404)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.home() / "bird-alert/data")
    parser.add_argument("--worker-dir", type=Path, default=Path.home() / "bird-alert/worker")
    parser.add_argument("--art", type=Path, help="Complete regional set with dims.json, masks.json and illustrations/")
    parser.add_argument("--port", type=int, default=8772)
    parser.add_argument("--art-status", action="store_true", help="List detected species and local art coverage")
    args = parser.parse_args()
    sys.path.insert(0, str(args.worker_dir.resolve()))
    import birdnet_worker
    station = Station(args.root, birdnet_worker, args.art)
    if args.art_status:
        print(json.dumps({"illustrated_species":len(station.species), "detected":station.recent(1000000)}, indent=2))
        return
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(Handler, station=station)) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
