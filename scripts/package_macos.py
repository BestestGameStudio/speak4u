"""Build the Apple silicon WebKit host and its separately downloadable engine."""
import gzip
import os
from hashlib import file_digest
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import tarfile
from zipfile import ZipFile
from tempfile import TemporaryDirectory

from package_release import ROOT, DIST, WHEEL, VERSION, NAME

MAC = ROOT / "packaging/macos"
BUILD = ROOT / "build"
APP = BUILD / "Speak4U.app"
ENGINE = DIST / f"{NAME}-engine.tar.gz"
DMG = DIST / f"{NAME}.dmg"


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def capture(*args):
    return subprocess.check_output(args, text=True).strip()


def bundle_media(runtime):
    """Relocate FFmpeg and its Homebrew libraries next to each other."""
    destination = runtime / "bin"
    cellar = Path(capture("brew", "--cellar")).resolve()
    copied = {}
    prefix = Path(capture("brew", "--prefix", os.environ.get("FFMPEG_FORMULA", "ffmpeg")))
    pending = [(prefix / "bin" / tool).resolve(strict=True) for tool in ("ffmpeg", "ffprobe")]
    while pending:
        source = pending.pop()
        if source.name in copied:
            if copied[source.name] != source:
                raise ValueError(f"Conflicting libraries: {source}")
            continue
        copied[source.name] = source
        target = destination / source.name
        shutil.copy(source, target)
        target.chmod(0o755)
        flags = []
        if source.suffix == ".dylib":
            flags.extend(["-id", "@loader_path/" + target.name])
        for line in capture("otool", "-L", source).splitlines()[1:]:
            original = line.strip().split(" (compatibility version")[0]
            if original.startswith(("/System/", "/usr/lib/")):
                continue
            dependency = Path(original).resolve()
            if dependency == source:
                continue
            if not dependency.is_relative_to(cellar):
                raise ValueError(f"Unsupported dependency of {source}: {original}")
            pending.append(dependency)
            flags.extend(["-change", original, "@loader_path/" + dependency.name])
        if flags:
            run("install_name_tool", *flags, target)
            run("codesign", "--force", "--sign", "-", target)
    for root in {cellar.joinpath(*item.relative_to(cellar).parts[:2]) for item in copied.values()}:
        folder = runtime / "licenses" / root.parent.name
        folder.mkdir(parents=True, exist_ok=True)
        for path in root.iterdir():
            if path.is_file() and path.name.upper().startswith(("COPYING", "LICENSE", "AUTHORS")):
                shutil.copy(path, folder)


def bundle_python(runtime):
    python = Path(capture("uv", "python", "find", "--system", "--managed-python", "3.14")).resolve()
    source = python.parents[1]
    (runtime / "bin").mkdir(parents=True)
    shutil.copy(python, runtime / "bin/python3.14")
    library = runtime / "lib/python3.14"
    shutil.copytree(source / "lib/python3.14", library,
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__"))
    shutil.copy(source / "lib/libpython3.14.dylib", runtime / "lib")
    site = library / "site-packages"
    run("uv", "pip", "install", "--python", python, "--target", site, "--link-mode", "copy",
        "--only-binary", ":all:", "-c", MAC / "constraints.txt", DIST / WHEEL)
    # Entry-point scripts and pip provenance include the build machine's absolute paths.
    if (site / "bin").exists():
        shutil.rmtree(site / "bin")
    for path in site.glob("*.dist-info/direct_url.json"):
        path.unlink()


def minimum_macos(runtime):
    # Homebrew and MLX ship different deployment targets for different build hosts.
    binaries = [runtime / "bin" / name for name in ("ffmpeg", "ffprobe", "python3.14")]
    binaries.extend(runtime.rglob("*.so"))
    binaries.extend(runtime.rglob("*.dylib"))
    versions = [(14, 0)]
    for offset in range(0, len(binaries), 100):
        commands = capture("otool", "-arch", "arm64", "-l", *binaries[offset:offset + 100])
        for line in commands.splitlines():
            if line.strip().startswith("minos "):
                versions.append(tuple(map(int, line.split()[1].split("."))))
    return ".".join(map(str, max(versions)))


def build_engine(runtime):
    bundle_python(runtime)
    bundle_media(runtime)
    site = runtime / "lib/python3.14/site-packages"
    for name in ("voiceu", "speak4u_ui", f"voiceu-{VERSION}.dist-info"):
        shutil.rmtree(site / name)
    for name in ("ffmpeg", "ffprobe"):
        run(runtime / "bin" / name, "-version", stdout=subprocess.DEVNULL)
    # Hosted runners may lack a Metal device. Check that the MLX extension is packaged
    # without initializing the GPU during the build.
    run(runtime / "bin/python3.14", "-I", "-B", "-c",
        "import importlib.util, soundfile, pymupdf; assert importlib.util.find_spec('mlx.core')",
        cwd=runtime)
    # Keep the cache key stable across rebuilds with unchanged dependencies.
    def normalize(info):
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        return info

    with (gzip.GzipFile(ENGINE, "wb", compresslevel=3, mtime=0) as output,
          tarfile.open(fileobj=output, mode="w") as archive):
        archive.add(runtime, arcname=".", filter=normalize)
    with ENGINE.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def build_app(app, runtime, digest):
    contents = app / "Contents"
    binary = contents / "MacOS/Speak4U"
    binary.parent.mkdir(parents=True)
    run("swiftc", "-O", "-target", "arm64-apple-macosx14.0", "-module-cache-path", BUILD / "swift-cache",
        MAC / "main.swift", MAC / "Engine.swift", "-o", binary)
    resources = contents / "Resources"
    with ZipFile(DIST / WHEEL) as wheel:
        wheel.extractall(resources / "app")
    run("swift", "-module-cache-path", BUILD / "swift-cache", MAC / "icon.swift", resources)
    with (contents / "Info.plist").open("wb") as file:
        plistlib.dump(dict(CFBundleName="Speak4U", CFBundleExecutable="Speak4U", CFBundlePackageType="APPL",
                           CFBundleIconFile="Speak4U.icns", CFBundleIdentifier="com.bestestgamestudio.speak4u",
                           CFBundleVersion=VERSION, CFBundleShortVersionString=VERSION,
                           LSMinimumSystemVersion=minimum_macos(runtime), NSHighResolutionCapable=True,
                           EngineSHA256=digest, EngineBytes=ENGINE.stat().st_size,
                           EngineURL=f"https://github.com/BestestGameStudio/speak4u/releases/download/v{VERSION}/{ENGINE.name}",
                           NSMicrophoneUsageDescription="Record voice samples and dialogue in Speak4U.",
                           NSAppTransportSecurity={"NSAllowsLocalNetworking": True}), file)
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--strict", app)


def package():
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("Build the macOS application on Apple silicon.")
    BUILD.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=BUILD) as temp:
        image = Path(temp) / "image"
        app = image / APP.name
        runtime = Path(temp) / "runtime"
        digest = build_engine(runtime)
        build_app(app, runtime, digest)
        (image / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-ov", "-volname", "Speak4U", "-format", "UDZO", "-fs", "HFS+",
            "-srcfolder", image, DMG)
        if APP.exists():
            APP.rename(Path(temp) / "previous.app")
        app.rename(APP)
    # Let a local build start before its matching GitHub release is published.
    nearby = BUILD / ENGINE.name
    if not nearby.is_symlink() and not nearby.exists():
        nearby.symlink_to(Path("..") / DIST.name / ENGINE.name)
    with DMG.open("rb") as file:
        dmg_digest = file_digest(file, "sha256").hexdigest()
    sums = DIST / "SHA256SUMS"
    lines = [line for line in sums.read_text().splitlines() if line.split()[-1] not in (DMG.name, ENGINE.name)]
    lines.extend([f"{dmg_digest}  {DMG.name}", f"{digest}  {ENGINE.name}"])
    sums.write_text("\n".join(lines) + "\n")
    print(f"Built {APP}, {DMG} and {ENGINE}")


if __name__ == "__main__":
    package()
