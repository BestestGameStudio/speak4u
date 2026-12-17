"""Local training screen backed by the existing Studio jobs and recordings API."""
import argparse
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from voiceu.training import TrainingWorkspace, catalogue
from voiceu.web import Handler

ROOT = Path(__file__).resolve().parent
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}
ASSETS = {
    "/" + path.relative_to(ROOT.parent).as_posix(): path
    for folder in (ROOT, ROOT.parent / "reactive-ui", ROOT.parent / "design-system")
    for path in folder.rglob("*")
    if path.is_file() and path.suffix in TYPES and not path.is_symlink()
}
ASSETS["/"] = ROOT / "index.html"


class TrainingHandler(Handler):
    def do_GET(self):
        if self.headers.get("Host") != self.host:
            return self.send_error(403)
        route = urlsplit(self.path).path
        if route == "/api/training":
            return self.json(catalogue(self.workspace))
        if route in ASSETS:
            path = ASSETS[route]
            return self.respond(200, path.read_bytes(), TYPES[path.suffix])
        if route in (
            "/api/job", "/recorder-worklet.js", "/dub.js", "/api/inventory",
            "/api/dub/projects", "/api/dub/project", "/api/dub/source",
            "/api/dub/transcript", "/api/dub/video", "/api/dub/take",
        ):
            return super().do_GET()
        self.send_error(404)

    def do_POST(self):
        if urlsplit(self.path).path not in (
            "/api/recordings", "/api/jobs", "/api/stop", "/api/dub/upload", "/api/dub/project", "/api/dub/take",
        ):
            return self.send_error(404)
        super().do_POST()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    workspace = TrainingWorkspace(args.workspace.resolve())
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(TrainingHandler, workspace)) as server:
        print(f"Training screen at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            workspace.stop()


if __name__ == "__main__":
    main()
