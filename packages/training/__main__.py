"""Local training screen backed by the existing Studio jobs and recordings API."""
import argparse
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from voiceu.training import TrainingWorkspace, catalogue
from voiceu.web import Handler

ROOT = Path(__file__).resolve().parent
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}
ASSET_ROOTS = {folder.name: folder for folder in (ROOT, ROOT.parent / "reactive-ui", ROOT.parent / "design-system")}


def asset_path(route):
    if route == "/":
        route = "/training/index.html"
    package, _, name = route.removeprefix("/").partition("/")
    folder = ASSET_ROOTS.get(package)
    if not folder or not name or ".." in name.split("/") or name.startswith("/"):
        return None
    path = folder / name
    if path.suffix in TYPES and path.is_file() and path.resolve() == path:
        return path
    return None


class TrainingHandler(Handler):
    def open_book(self, data):
        return self.workspace.books.open(data)

    def do_GET(self):
        if self.headers.get("Host") != self.host:
            return self.send_error(403)
        route = urlsplit(self.path).path
        if route == "/api/training":
            return self.json(catalogue(self.workspace))
        if route == "/api/book/page":
            query = parse_qs(urlsplit(self.path).query)
            try:
                image = self.workspace.books.render(query["id"][0], int(query["page"][0]))
            except (KeyError, ValueError, RuntimeError, OSError):
                return self.send_error(404)
            return self.respond(200, image, "image/png")
        if route == "/api/reference-audio":
            key = parse_qs(urlsplit(self.path).query).get("file", [""])[0]
            try:
                path = self.workspace.reference_audio(key)
                return self.send_media(path, "audio/wav")
            except (BrokenPipeError, ConnectionResetError):
                return
            except (ValueError, OSError):
                return self.send_error(404)
        path = asset_path(route)
        if path:
            return self.respond(200, path.read_bytes(), TYPES[path.suffix])
        if route in (
            "/listen.js", "/reading", "/audio", "/api/job", "/recorder-worklet.js", "/dub.js", "/api/inventory",
            "/api/dub/projects", "/api/dub/project", "/api/dub/source",
            "/api/dub/transcript", "/api/dub/video", "/api/dub/take",
        ):
            return super().do_GET()
        self.send_error(404)

    def do_POST(self):
        if urlsplit(self.path).path == "/api/reading/save":
            if self.headers.get("Host") != self.host or self.headers.get("Origin") != f"http://{self.host}":
                return self.send_error(403)
            query = parse_qs(urlsplit(self.path).query)
            try:
                path = self.workspace.save_reading(query["id"][0], int(query["count"][0]))
            except ValueError as error:
                return self.json({"error": str(error)}, 400)
            except (OSError, RuntimeError, KeyError):
                return self.json({"error": "Could not save the reading. Check the book and available space."}, 400)
            return self.json({"file": path})
        if urlsplit(self.path).path not in (
            "/api/book", "/api/recordings", "/api/jobs", "/api/stop", "/api/dub/upload", "/api/dub/project", "/api/dub/take",
        ):
            return self.send_error(404)
        super().do_POST()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--open", action="store_true", help="Open Speak4U in the default browser")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    args = parser.parse_args()
    workspace = TrainingWorkspace(args.workspace.resolve())
    with ThreadingHTTPServer(("127.0.0.1", args.port), partial(TrainingHandler, workspace)) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"Speak4U at {url}", flush=True)
        if args.open:
            import webbrowser
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            workspace.stop()


if __name__ == "__main__":
    main()
