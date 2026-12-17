"""Verify the shipped wheel by serving it from outside the checkout."""
from hashlib import file_digest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from package_macos import APP, DMG, ENGINE
from package_release import DIST, NAME, WHEEL


def check_desktop(root):
    subprocess.run(["hdiutil", "verify", DMG], check=True)
    subprocess.run(["codesign", "--verify", "--strict", APP], check=True)
    if DMG.stat().st_size > 10 * 1024 * 1024:
        raise ValueError("Desktop installer unexpectedly exceeds 10 MiB")
    executable = APP / "Contents/MacOS/Speak4U"
    env = {**os.environ, "SPEAK4U_WORKSPACE": str(root / "workspace"),
           "SPEAK4U_TEST_CACHE": str(root / "cache")}
    # A local build can use the adjacent engine even before a release is published.
    subprocess.run([executable, "--smoke-test"], cwd=root, env=env, check=True, timeout=240)
    env["SPEAK4U_TEST_CACHE"] = str(root / "download cache")
    # Serve only the artifacts, including a deliberately invalid engine.
    fixture = root / "download"
    fixture.mkdir()
    (fixture / ENGINE.name).symlink_to(ENGINE)
    (fixture / "invalid").write_bytes(b"wrong engine")
    handler = partial(SimpleHTTPRequestHandler, directory=str(fixture))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as http:
        Thread(target=http.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{http.server_port}/"
        try:
            env["SPEAK4U_TEST_URL"] = base + "invalid"
            invalid = subprocess.run([executable, "--smoke-test"], cwd=root, env=env,
                                     stdout=subprocess.PIPE, text=True, timeout=60)
            if invalid.returncode != 1 or "checksum" not in invalid.stdout:
                raise ValueError("Expected the desktop app to reject a bad engine checksum")
            env["SPEAK4U_TEST_URL"] = base + ENGINE.name
            subprocess.run([executable, "--smoke-test"], cwd=root, env=env, check=True, timeout=240)
        finally:
            http.shutdown()
    # The local release server is now offline. The app must reuse the verified engine.
    subprocess.run([executable, "--smoke-test"], cwd=root, env=env, check=True, timeout=60)


def check():
    archive = DIST / f"{NAME}.zip"
    wheel = DIST / WHEEL
    for path in (archive, wheel, DMG, ENGINE):
        with path.open("rb") as file:
            digest = file_digest(file, "sha256").hexdigest()
        if f"{digest}  {path.name}" not in (DIST / "SHA256SUMS").read_text().splitlines():
            raise ValueError(f"Wrong checksum for {path.name}")
    with TemporaryDirectory() as temp:
        root = Path(temp)
        check_desktop(root)
        with ZipFile(archive) as package:
            launcher = package.getinfo("Speak4U/Start-Speak4U.command")
            if not (launcher.external_attr >> 16) & 0o111:
                raise ValueError("Launcher is not executable")
            subprocess.run(["bash", "-n"], input=package.read(launcher), check=True)
            if package.read(f"Speak4U/{WHEEL}") != wheel.read_bytes():
                raise ValueError("The launcher ZIP contains a different wheel")
        target = root / "installed"
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                        "--target", str(target), str(wheel)], cwd=root, check=True)
        env = {**os.environ, "PYTHONPATH": str(target)}
        subprocess.run([target / "bin/voiceu", "--help"], cwd=root, env=env, check=True, stdout=subprocess.DEVNULL)
        with subprocess.Popen([target / "bin/speak4u", "--port", "0"], cwd=root, env=env,
                              stdout=subprocess.PIPE, text=True) as server:
            try:
                url = server.stdout.readline().strip().removeprefix("Speak4U at ")
                if not url.startswith("http://127.0.0.1:"):
                    raise RuntimeError("Packaged server failed to start")
                for route in ("/", "/api/training", "/training/screen.js", "/training/generation.js",
                              "/training/reader.js", "/training/book-playback.js", "/training/dub.js",
                              "/design-system/fonts/D-DIN-Bold.woff2", "/design-system/components/player/player.js",
                              "/reactive-ui/signal.js", "/listen.js", "/dub.js"):
                    with urlopen(url + route, timeout=5) as response:
                        if not response.read():
                            raise ValueError(f"Empty response for {route}")
                print("Packaged CLI, UI and release files verified.")
            finally:
                server.terminate()


if __name__ == "__main__":
    check()
