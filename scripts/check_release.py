"""Verify the shipped wheel by serving it from outside the checkout."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from package_release import DIST, NAME, WHEEL


def check():
    archive = DIST / f"{NAME}.zip"
    wheel = DIST / WHEEL
    for path in (archive, wheel):
        digest = sha256(path.read_bytes()).hexdigest()
        if f"{digest}  {path.name}" not in (DIST / "SHA256SUMS").read_text().splitlines():
            raise ValueError(f"Wrong checksum for {path.name}")
    with TemporaryDirectory() as temp:
        root = Path(temp)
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
