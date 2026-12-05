from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import signal
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

MODEL_ID = "mlx-community/Spark-TTS-0.5B-bf16"
SAMPLE_RATE = 16_000


def _stable_split(source: str, validation_percent: int) -> str:
    value = int(hashlib.sha256(source.encode()).hexdigest()[:8], 16) % 100
    return "validation" if value < validation_percent else "train"


def _transcribe(path: Path, model: str, language: str | None) -> str:
    try:
        import mlx_whisper
    except ImportError as exc:
        raise RuntimeError("Install mlx-whisper in the project environment") from exc
    options = {"path_or_hf_repo": model}
    if language:
        options["language"] = language
    return mlx_whisper.transcribe(str(path), **options)["text"].strip()


def prepare(args: argparse.Namespace) -> None:
    root, out = Path(args.input).expanduser(), Path(args.output).expanduser()
    if not root.is_dir():
        raise SystemExit(f"Input folder does not exist: {root}")
    out.mkdir(parents=True, exist_ok=True)
    wav_dir = out / "clips"
    wav_dir.mkdir(exist_ok=True)
    sources = sorted(p for p in root.rglob("*") if p.suffix.lower() in {".wav", ".flac", ".aiff", ".aif", ".ogg", ".mp3", ".m4a"})
    if not sources:
        raise SystemExit(f"No supported audio recordings found in {root}")
    manifest = out / "manifest.jsonl"
    rows: list[dict] = []
    max_frames = args.clip_seconds * SAMPLE_RATE
    min_frames = args.min_seconds * SAMPLE_RATE
    for source in sources:
        audio, rate = sf.read(source, dtype="float32", always_2d=True)
        mono = audio.mean(axis=1)
        if rate != SAMPLE_RATE:
            # scipy's polyphase resampler keeps preprocessing lightweight and deterministic.
            from scipy.signal import resample_poly
            divisor = math.gcd(rate, SAMPLE_RATE)
            mono = resample_poly(mono, SAMPLE_RATE // divisor, rate // divisor).astype(np.float32)
        # Fixed overlapping windows are predictable and avoid cutting in the middle of
        # an audio decoder's opaque silence detector. Transcripts remain editable.
        hop = int(max_frames * (1 - args.overlap))
        source_key = str(source.relative_to(root))
        for index, start in enumerate(range(0, len(mono), hop)):
            chunk = mono[start : start + max_frames]
            if len(chunk) < min_frames:
                continue
            digest = hashlib.sha1(f"{source_key}:{index}".encode()).hexdigest()[:12]
            dest = wav_dir / f"{digest}.wav"
            sf.write(dest, chunk, SAMPLE_RATE, subtype="PCM_16")
            text = _transcribe(dest, args.whisper_model, args.language) if not args.no_transcribe else ""
            rows.append({"audio": str(dest.resolve()), "text": text, "split": _stable_split(source_key, args.validation_percent), "source": source_key, "start_seconds": round(start / SAMPLE_RATE, 3)})
            print(f"{dest.name}: {text or '[transcript pending]'}")
    with manifest.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Prepared {len(rows)} clips at {out}; review transcripts in {manifest}")


def _read_manifest(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for i, row in enumerate(rows, 1):
        if not Path(row["audio"]).is_file() or not row.get("text", "").strip():
            raise SystemExit(f"Manifest row {i} needs an existing audio path and non-empty transcript")
    return rows


def train(args: argparse.Namespace) -> None:
    if sys.platform != "darwin" or not os.uname().machine == "arm64":
        raise SystemExit("Spark-TTS MLX training requires Apple silicon running macOS")
    manifest = Path(args.manifest).expanduser()
    rows = _read_manifest(manifest)
    training = [dict(audio=r["audio"], text=r["text"]) for r in rows if r.get("split") == "train"]
    if not training:
        raise SystemExit("Manifest has no training rows")
    training = Dataset.from_list(training).cast_column("audio", Audio(sampling_rate=SAMPLE_RATE))
    try:
        from mlx_tune import FastTTSModel, TTSSFTTrainer, TTSSFTConfig, TTSDataCollator
        from datasets import Audio, Dataset
    except ImportError as exc:
        raise SystemExit("Install dependencies with: uv sync (or pip install -e '.[audio]')") from exc
    output = Path(args.output).expanduser()
    output.mkdir(parents=True, exist_ok=True)
    model, tokenizer = FastTTSModel.from_pretrained(args.model, max_seq_length=args.max_seq_length)
    model = FastTTSModel.get_peft_model(model, r=args.rank, lora_alpha=args.rank, target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
    if args.resume:
        # mlx-tune's Spark example documents adapter checkpoints, not optimizer-state
        # resume. Continue from adapter weights with a fresh optimizer state.
        model.load_adapter(args.resume)
    collator = TTSDataCollator(model=model, tokenizer=tokenizer, text_column="text", audio_column="audio")
    config_kwargs = dict(
        output_dir=str(output), per_device_train_batch_size=1,
        gradient_accumulation_steps=args.gradient_accumulation,
        learning_rate=args.learning_rate, max_steps=args.steps,
        logging_steps=1,
        sample_rate=SAMPLE_RATE, train_on_completions=True,
        dataloader_num_workers=0,
    )
    trainer = TTSSFTTrainer(model=model, tokenizer=tokenizer, data_collator=collator, train_dataset=training, args=TTSSFTConfig(**config_kwargs))
    checkpoint_dir = output / "checkpoints"
    checkpoint_dir.mkdir(exist_ok=True)
    def save_checkpoint(signum=None, frame=None):
        path = checkpoint_dir / "adapter-interrupted"
        model.save_pretrained(str(path))
        print(f"\nAdapter checkpoint saved to {path}; resume with --resume {path}")
        if signum is not None:
            raise KeyboardInterrupt
    signal.signal(signal.SIGINT, save_checkpoint)
    try:
        result = trainer.train()
    except KeyboardInterrupt:
        return
    adapter_dir = output / "final_adapter"
    model.save_pretrained(str(adapter_dir))
    (output / "run.json").write_text(json.dumps({"model": args.model, "rank": args.rank, "learning_rate": args.learning_rate, "gradient_accumulation": args.gradient_accumulation, "steps": args.steps, "train_clips": len(training), "metrics": result.metrics}, indent=2, default=str), encoding="utf-8")
    print(f"Adapter saved to {adapter_dir}")


def synthesize(args: argparse.Namespace) -> None:
    try:
        from mlx_tune import FastTTSModel
    except ImportError as exc:
        raise SystemExit("Install mlx-tune with audio support first") from exc
    model, tokenizer = FastTTSModel.from_pretrained(args.model, max_seq_length=args.max_seq_length)
    if args.adapter:
        model.load_adapter(args.adapter)
    if args.reference:
        raise SystemExit("mlx-tune's documented Spark-TTS inference API does not accept reference audio; prompt-audio cloning is not available in this CLI.")
    FastTTSModel.for_inference(model)
    waveform = model.generate(args.text, speaker=args.speaker, max_tokens=args.max_tokens)
    sf.write(args.output, np.asarray(waveform).squeeze(), SAMPLE_RATE)
    print(f"Wrote {args.output}")


def evaluate(args: argparse.Namespace) -> None:
    rows = [r for r in _read_manifest(Path(args.manifest).expanduser()) if r.get("split") == "validation"]
    if not rows:
        raise SystemExit("No held-out validation rows in manifest")
    out = Path(args.output).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    # Compare the adapted model with the base model on held-out text.
    for i, row in enumerate(rows):
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", row["text"][:32]).strip("_") or f"clip_{i}"
        for name, adapter in (("adapted", args.adapter), ("base_model", None)):
            ns = argparse.Namespace(model=args.model, max_seq_length=args.max_seq_length, adapter=adapter, text=row["text"], speaker=None, max_tokens=1250, reference=None, output=str(out / f"{i:04d}_{slug}_{name}.wav"))
            synthesize(ns)
    with (out / "comparisons.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["text", "reference", "adapted", "base_model"])
        writer.writeheader()
        for i, row in enumerate(rows):
            slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", row["text"][:32]).strip("_") or f"clip_{i}"
            writer.writerow({"text": row["text"], "reference": row["audio"], "adapted": f"{i:04d}_{slug}_adapted.wav", "base_model": f"{i:04d}_{slug}_base_model.wav"})
    print(f"Wrote held-out comparison files to {out}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="voiceu", description="Local Spark-TTS fine-tuning and inference")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="Segment recordings and transcribe clips locally with MLX Whisper")
    p.add_argument("input"); p.add_argument("output")
    p.add_argument("--clip-seconds", type=int, default=8); p.add_argument("--min-seconds", type=int, default=3)
    p.add_argument("--overlap", type=float, default=0.0); p.add_argument("--validation-percent", type=int, default=15)
    p.add_argument("--whisper-model", default="mlx-community/whisper-small-mlx")
    p.add_argument("--language"); p.add_argument("--no-transcribe", action="store_true")
    p.set_defaults(func=prepare)
    t = sub.add_parser("train", help="Fine-tune Spark-TTS with MLX LoRA")
    t.add_argument("manifest"); t.add_argument("output")
    t.add_argument("--model", default=MODEL_ID); t.add_argument("--rank", type=int, default=16)
    t.add_argument("--batch-size", type=int, default=1); t.add_argument("--learning-rate", type=float, default=2e-4)
    t.add_argument("--gradient-accumulation", type=int, default=4); t.add_argument("--steps", type=int, default=500)
    t.add_argument("--max-seq-length", type=int, default=1024)
    t.add_argument("--resume"); t.set_defaults(func=train)
    s = sub.add_parser("speak", help="Generate speech with a local model and optional adapter")
    s.add_argument("text"); s.add_argument("output"); s.add_argument("--model", default=MODEL_ID)
    s.add_argument("--adapter"); s.add_argument("--reference", help="Reserved; documented mlx-tune Spark API does not yet support prompt audio")
    s.add_argument("--speaker"); s.add_argument("--max-tokens", type=int, default=1250)
    s.add_argument("--max-seq-length", type=int, default=1024); s.set_defaults(func=synthesize)
    e = sub.add_parser("evaluate", help="Generate held-out adapter and base-model comparison audio")
    e.add_argument("manifest"); e.add_argument("adapter"); e.add_argument("output")
    e.add_argument("--model", default=MODEL_ID); e.add_argument("--max-seq-length", type=int, default=1024); e.set_defaults(func=evaluate)
    args = parser.parse_args()
    if getattr(args, "batch_size", 1) != 1:
        parser.error("This 16 GB preset requires batch size 1")
    if args.command == "prepare" and not (0 <= args.validation_percent < 100):
        parser.error("--validation-percent must be in [0, 100)")
    if args.command == "prepare" and not (0 <= args.overlap < 0.9):
        parser.error("--overlap must be in [0, 0.9)")
    if args.command == "prepare" and not (3 <= args.min_seconds <= args.clip_seconds <= 10):
        parser.error("clip lengths must satisfy 3 <= --min-seconds <= --clip-seconds <= 10")
    args.func(args)


if __name__ == "__main__":
    main()
