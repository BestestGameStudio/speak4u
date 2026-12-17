"""Build only the Python packages and UI assets, independent of workspace data."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
NAME = f"Speak4U-{VERSION}-macos-arm64"
WHEEL = f"voiceu-{VERSION}-py3-none-any.whl"


def build():
    if os.environ.get("GITHUB_REF_TYPE") == "tag" and os.environ.get("GITHUB_REF_NAME") != f"v{VERSION}":
        raise SystemExit(f"Release tag must match pyproject.toml (v{VERSION}).")
    DIST.mkdir(exist_ok=True)
    with TemporaryDirectory() as temp:
        # Build in a clean tree so stale build files never enter the wheel.
        source = Path(temp)
        shutil.copy(ROOT / "pyproject.toml", source)
        for package in ("voiceu", "packages"):
            shutil.copytree(ROOT / package, source / package, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                        "--disable-pip-version-check", "--no-cache-dir", "--no-index", "--wheel-dir", str(DIST), "."],
                       cwd=source, check=True)
    wheel = DIST / WHEEL
    archive = DIST / f"{NAME}.zip"
    with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
        for path in (wheel, ROOT / "scripts/Start-Speak4U.command", ROOT / "packages/training/README.md"):
            bundle.write(path, f"Speak4U/{path.name}")
    checksums = "".join(f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in (archive, wheel))
    (DIST / "SHA256SUMS").write_text(checksums)
    print(checksums, end="")


if __name__ == "__main__":
    build()
