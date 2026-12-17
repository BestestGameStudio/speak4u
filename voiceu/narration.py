"""Render ordered narration with optional parallel inference and streaming MP3 output."""

from collections import deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager, ExitStack
from copy import copy
from multiprocessing import get_context
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import numpy as np
import soundfile as sf

from .books import passages, _sentence_end


def _pace(path, text, boundary=None):
    audio, rate = sf.read(path, dtype="float32")
    frame = rate // 100
    padded = np.pad(audio, (0, -len(audio) % frame))
    rms = np.sqrt(np.mean(padded.reshape(-1, frame) ** 2, axis=1))
    active = np.flatnonzero(rms > max(0.0005, float(rms.max()) * 0.01))
    if not len(active):
        return
    # Keep a little room for soft consonants at either end of the speech.
    start = max(0, (int(active[0]) - 4) * frame)
    end = (int(active[-1]) + 1) * frame
    if boundary:
        # Preserve the model's release within a range appropriate to the join.
        low, high = {"continuation": (4, 7), "clause": (8, 16),
                     "sentence": (16, 32), "paragraph": (30, 48)}[boundary]
        gap = min(high, max(low, (len(audio) - end) // frame))
    else:
        gap = 22 if _sentence_end(text.split()[-1]) else 8
    stop = end + gap * frame
    sf.write(path, np.pad(audio[start:stop], (0, max(0, stop - len(audio)))), rate)


@contextmanager
def _encoder(destination, title, track, rate):
    temporary = destination.with_suffix(".partial")
    try:
        with subprocess.Popen([
            "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "s16le", "-ac", "1",
            "-ar", str(rate), "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", "96k",
            "-metadata", f"title={title}", "-metadata", f"track={track}", "-f", "mp3", str(temporary),
        ], stdin=subprocess.PIPE) as process:
            try:
                yield process.stdin
                process.stdin.close()
                if process.wait():
                    raise RuntimeError("MP3 encoding failed.")
            except BaseException:
                process.terminate()
                raise
        temporary.replace(destination)
        print(f"Saved {destination.name}", flush=True)
    finally:
        temporary.unlink(missing_ok=True)


def _generate(args, model, synthesize):
    synthesize(args, model)
    _pace(args.output, args.text, args.boundary)


def _init_worker(args, load, synthesize):
    global _worker_model, _worker_synthesize
    _worker_model = load(args, args.adapter)
    _worker_synthesize = synthesize


def _worker(args):
    _generate(args, _worker_model, _worker_synthesize)


def _ordered_audio(args, parts, voice, load, synthesize, pool):
    # Keep at most four passages in flight, even for a book with thousands of sections.
    pending = deque()
    model = None
    for i, (_, text, boundary) in enumerate(parts):
        task = copy(args)
        task.text = text
        task.boundary = boundary
        task.output = Path(args.plan).parent / f"{i}.wav"
        key = hashlib.sha256(repr((voice, text, boundary)).encode()).hexdigest()
        saved = Path(args.cache) / f"voiceu-{key}.wav"
        future = None
        if not saved.exists() and not any(item[1] == saved for item in pending):
            if pool:
                future = pool.submit(_worker, task)
            else:
                if model is None:
                    model = load(args, args.adapter)
                _generate(task, model, synthesize)
        pending.append((task.output, saved, future))
        while pending and (not pool or len(pending) >= 4 or i == len(parts) - 1):
            output, cached, result = pending.popleft()
            if result:
                result.result()
            if cached.exists():
                os.link(cached, output)
                cached.touch()
                print(f"Reused passage {int(output.stem)+1}")
            else:
                os.link(output, cached)
            yield output


def _trim_cache(cache, budget=512 * 1024 * 1024):
    entries = [p for p in cache.glob("voiceu-*.wav") if p.stat().st_nlink == 1]
    for path in sorted(entries, key=lambda p: p.stat().st_mtime_ns, reverse=True):
        budget -= path.stat().st_size
        if budget < 0:
            path.unlink()


def passage_ranges(sections, parts):
    """Match ordered phrases back to source words across heading and hyphen cleanup."""
    from .spark_reading import _clean

    def length(text):
        return len("".join(_clean(text).split()).replace(":", ""))

    previous = None
    for section, phrase, _ in parts:
        if section != previous:
            previous = section
            words = sections[section].split()
            end = 0
        start = end
        remaining = length(phrase)
        while end < len(words) and (remaining > 0 or end == start):
            remaining -= length(words[end])
            end += 1
        yield start, end


def render(args, load, synthesize, selected_base):
    plan = Path(args.plan)
    data = json.loads(plan.read_text(encoding="utf-8"))
    highlight = data.get("highlight", False)
    if selected_base[1] == "spark":
        from .spark_reading import spark_passages

        pdf = all(re.fullmatch(r"Page [0-9]+", title) for title in data["titles"])
        parts = list(spark_passages(data["sections"], pdf=pdf, split=args.split or highlight))
    else:
        parts = [(section, text, None) for section, text in passages(data["sections"])]
    if not parts:
        raise ValueError("No readable text in this range.")
    ranges = passage_ranges(data["sections"], parts)
    cache = Path(args.cache)
    adapter = Path(args.adapter)
    identity = [(str(path), path.stat().st_size, path.stat().st_mtime_ns)
                for path in sorted(adapter.rglob("*")) if path.is_file()]
    voice = repr((adapter.resolve(), selected_base, identity))
    if args.export:
        args.export.mkdir(parents=True, exist_ok=False)
    with ExitStack() as workers, ExitStack() as encoder:
        pool = None
        if args.export and getattr(args, "workers", 1) == 2 and len(parts) > 1:
            pool = workers.enter_context(ProcessPoolExecutor(
                max_workers=2, mp_context=get_context("spawn"),
                initializer=_init_worker, initargs=(args, load, synthesize),
            ))
        stream = None
        for i, path in enumerate(_ordered_audio(args, parts, voice, load, synthesize, pool)):
            section = parts[i][0]
            info = sf.info(path)
            span = " %d %d" % next(ranges) if highlight else ""
            print(f"Passage {i+1}/{len(parts)} {section} {info.duration}{span}", flush=True)
            if not args.export:
                continue
            if stream is None:
                title = data["titles"][section] if args.split else data["book"]
                name = re.sub(r"[^\w .-]", "_", title)[:60].strip(" .") or "Audiobook"
                track = section + 1 if args.split else 1
                filename = f"{track:04d} - {name}.mp3" if args.split else f"{name}.mp3"
                stream = encoder.enter_context(_encoder(args.export / filename, title, track, info.samplerate))
            with sf.SoundFile(path) as audio:
                for block in audio.blocks(blocksize=16384, dtype="int16"):
                    stream.write(block.tobytes())
            if args.split and (i + 1 == len(parts) or parts[i+1][0] != section):
                encoder.close()
                stream = None
    _trim_cache(cache)
