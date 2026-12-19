from __future__ import annotations

import argparse
import csv
from contextlib import contextmanager
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import soundfile as sf

from . import AUDIO_EXTENSIONS
from .spark_recovery import _reduced_lora_strength, _split_text
from .models import QWEN_BOUND_REFERENCE, QWEN_REFERENCE_AUDIO, QWEN_REFERENCE_TEXT, SPARK_MODEL, resolve_base

MODEL_ID = SPARK_MODEL
SAMPLE_RATE = 16_000
WHISPER_MODEL_ID = "mlx-community/whisper-small-mlx"
SPEAKER_TOKEN_COUNT = 32
SPEAKER_TOKEN_FILE = "speaker_tokens.json"
LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]

SPARK_FILES = (
    ("config.json",), ("tokenizer.json",), ("audio_tokenizer_config.yaml",),
    ("model.safetensors", "model.safetensors.index.json"),
    ("BiCodec/config.yaml",), ("BiCodec/model.safetensors",),
    ("wav2vec2-large-xlsr-53/config.json",), ("wav2vec2-large-xlsr-53/model.safetensors",),
    ("wav2vec2-large-xlsr-53/preprocessor_config.json",),
)
QWEN_FILES = (
    ("config.json",), ("vocab.json",), ("merges.txt",), ("tokenizer_config.json",),
    ("model.safetensors", "model.safetensors.index.json"),
    ("speech_tokenizer/config.json",), ("speech_tokenizer/model.safetensors",),
)
WHISPER_FILES = (("config.json",), ("weights.safetensors", "weights.npz"))


def _model_path(name: str, required: tuple[tuple[str, ...], ...]) -> Path:
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    path = Path(name).expanduser()
    if path.is_dir():
        return path.resolve()
    if name.startswith((".", "/", "~")):
        raise SystemExit(f"Model folder not found: {path}")
    patterns = ["*.json", "*.yaml", "*.safetensors", "*.npz", "*.txt", "*.model"]

    def complete(snapshot):
        if not all(any((snapshot / file).is_file() for file in group) for group in required):
            return False
        index = snapshot / "model.safetensors.index.json"
        if index.is_file() and not (snapshot / "model.safetensors").is_file():
            files = json.loads(index.read_text(encoding="utf-8"))["weight_map"].values()
            return all((snapshot / file).is_file() for file in files)
        return True

    try:
        cached = Path(snapshot_download(name, allow_patterns=patterns, local_files_only=True))
    except LocalEntryNotFoundError:
        cached = None
    if cached is not None and complete(cached):
        return cached

    print(f"Downloading missing model files for {name}…", flush=True)
    try:
        downloaded = Path(snapshot_download(name, allow_patterns=patterns))
    except LocalEntryNotFoundError as exc:
        raise SystemExit(f"Model files for {name} are unavailable. Connect to download them or pass a local model folder.") from exc
    if not complete(downloaded):
        raise SystemExit(f"The downloaded snapshot for {name} is missing files required by Voiceu.")
    return downloaded


def _source_splits(sources: set[str], validation_percent: int) -> dict[str, str]:
    ranked = sorted(sources, key=lambda source: hashlib.sha256(source.encode()).digest())
    held_out = 0
    if validation_percent > 0 and len(ranked) >= 2:
        held_out = min(len(ranked) - 1, max(1, round(len(ranked) * validation_percent / 100)))
    validation = set(ranked[:held_out])
    return {source: "validation" if source in validation else "train" for source in ranked}


def _transcribe(path: Path, model: str, language: str | None) -> str:
    try:
        import mlx_whisper
    except ImportError as exc:
        raise RuntimeError("Install mlx-whisper in the project environment") from exc
    options = {"path_or_hf_repo": model}
    if language:
        options["language"] = language
    return mlx_whisper.transcribe(str(path), **options)["text"].strip()


def transcribe_reference(args: argparse.Namespace) -> None:
    source = Path(args.input).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    if source == output or output.suffix.lower() != ".wav":
        raise SystemExit("Choose a separate WAV output path.")
    draft = output.with_suffix(".wav.part")
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        print("Preparing reference WAV", flush=True)
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(source),
            "-t", "31", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le",
            "-f", "wav", str(draft),
        ], check=True)
        duration = sf.info(draft).duration
        if not 0 < duration <= 30:
            raise SystemExit("Choose a reference clip up to 30 seconds long that contains speech.")
        draft.replace(output)
    finally:
        draft.unlink(missing_ok=True)

    model = _model_path(args.whisper_model, WHISPER_FILES)
    print("Transcribing reference audio with Whisper", flush=True)
    transcript = _transcribe(output, str(model), args.language)
    output.with_suffix(".txt").write_text(transcript + "\n", encoding="utf-8")
    print("Reference transcript saved" if transcript else "Whisper found no transcript. The WAV is still available.")


def prepare(args: argparse.Namespace) -> None:
    root, out = Path(args.input).expanduser(), Path(args.output).expanduser()
    if not root.is_dir():
        raise SystemExit(f"Input folder does not exist: {root}")
    out.mkdir(parents=True, exist_ok=True)
    wav_dir = out / "clips"
    wav_dir.mkdir(exist_ok=True)
    sources = sorted(
        p for p in root.rglob("*")
        if p.is_file() and not p.resolve().is_relative_to(wav_dir.resolve())
        and p.suffix.lower() in AUDIO_EXTENSIONS
    )
    if not sources:
        raise SystemExit(f"No supported audio recordings found in {root}")
    manifest = out / "manifest.jsonl"
    rows: list[dict] = []
    max_frames = args.clip_seconds * SAMPLE_RATE
    min_frames = args.min_seconds * SAMPLE_RATE
    whisper_path = None
    for index, source in enumerate(sources, 1):
        print(f"Preparing recording {index}/{len(sources)}: {source.name}", flush=True)
        if source.suffix.lower() == ".m4a":
            decoded = subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-i", str(source),
                 "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "pipe:1"],
                check=True, stdout=subprocess.PIPE,
            )
            mono, rate = np.frombuffer(decoded.stdout, dtype="<f4"), SAMPLE_RATE
        else:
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
            text = ""
            if not args.no_transcribe:
                if whisper_path is None:
                    whisper_path = _model_path(args.whisper_model, WHISPER_FILES)
                text = _transcribe(dest, str(whisper_path), args.language)
            rows.append({"audio": str(dest.resolve()), "text": text, "source": source_key, "start_seconds": round(start / SAMPLE_RATE, 3)})
            print(f"{dest.name}: {text or '[transcript pending]'}")
    if not rows:
        raise SystemExit(f"No usable clips. Add a recording at least {args.min_seconds} seconds long.")
    splits = _source_splits({row["source"] for row in rows}, args.validation_percent)
    train_count = 0
    with manifest.open("w", encoding="utf-8") as f:
        for row in rows:
            row["split"] = splits[row["source"]]
            train_count += row["split"] == "train"
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Prepared {train_count} training and {len(rows) - train_count} validation clips at {out}")
    print(f"Review transcripts in {manifest}")


def _read_manifest(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for i, row in enumerate(rows, 1):
        if not Path(row["audio"]).is_file() or not row.get("text", "").strip():
            raise SystemExit(f"Manifest row {i} needs an existing audio path and non-empty transcript")
    return rows


def _load_adapter(model, path: str) -> None:
    from mlx_tune import FastTTSModel

    directory = Path(path).expanduser()
    config = json.loads((directory / "adapter_config.json").read_text(encoding="utf-8"))
    parameters = config["lora_parameters"]
    FastTTSModel.get_peft_model(
        model, r=parameters["rank"], lora_alpha=parameters["alpha"],
        target_modules=parameters["keys"], lora_dropout=parameters.get("dropout", 0.0),
    )
    model.load_adapter(str(directory))


def _load_spark(model_path: str, max_seq_length: int):
    from mlx_audio.tts import load
    from mlx_tune.audio_profiles import TTS_PROFILES
    from mlx_tune.tts import TTSModelWrapper

    spark = load(str(_model_path(model_path, SPARK_FILES)), model_type="spark")
    model = TTSModelWrapper(
        model=spark.model, tokenizer=spark.tokenizer, codec=spark._audio_tokenizer,
        model_name=model_path, codec_model_name=None, max_seq_length=max_seq_length,
        profile=TTS_PROFILES["spark"], full_model=spark,
    )
    return model, spark.tokenizer


def _load_training_base(model_name, family, max_seq_length):
    if family == "qwen3_tts":
        from .qwen_tts import load_qwen

        return load_qwen(_model_path(model_name, QWEN_FILES), model_name, max_seq_length)
    return _load_spark(model_name, max_seq_length)


def _selected_base(model, adapter=None):
    try:
        return resolve_base(model, adapter)
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from exc


def _encode_speaker(spark, audio):
    tokens, _ = spark._audio_tokenizer.tokenize(str(audio))
    return _validate_speaker_tokens(np.asarray(tokens).reshape(-1).tolist())


def _validate_speaker_tokens(tokens):
    if (
        not isinstance(tokens, list) or len(tokens) != SPEAKER_TOKEN_COUNT
        or any(type(token) is not int or not 0 <= token < 4096 for token in tokens)
    ):
        raise SystemExit("Expected 32 valid Spark-TTS speaker tokens.")
    return tokens


def _save_speaker_tokens(adapter, tokens):
    with NamedTemporaryFile(dir=adapter, mode="w", encoding="utf-8", delete=False) as file:
        draft = Path(file.name)
        try:
            file.write(json.dumps(tokens) + "\n")
            file.close()
            draft.replace(adapter / SPEAKER_TOKEN_FILE)
        finally:
            draft.unlink(missing_ok=True)


def _saved_qwen_reference(adapter):
    directory = Path(adapter).expanduser()
    bound = directory / QWEN_BOUND_REFERENCE
    if bound.is_file():
        with sf.SoundFile(bound) as audio:
            return str(bound), json.loads(audio.comment)["transcript"]
    audio, transcript = directory / QWEN_REFERENCE_AUDIO, directory / QWEN_REFERENCE_TEXT
    if not audio.is_file() or not transcript.is_file():
        return None, None
    return str(audio), transcript.read_text(encoding="utf-8").strip()


def bind_voice(args):
    directory = Path(args.adapter).expanduser()
    reference = Path(args.reference).expanduser()
    model_name, family = _selected_base(args.model, directory)
    if family == "qwen3_tts":
        with NamedTemporaryFile(dir=directory, suffix=".wav", delete=False) as file:
            draft = Path(file.name)
        try:
            shutil.copyfile(reference, draft)
            with sf.SoundFile(draft, mode="r+") as audio:
                if audio.format not in {"WAV", "WAVEX", "RF64"} or not len(audio):
                    raise SystemExit("Choose a nonempty reference WAV.")
                # Store waveform and text together so readers see a complete binding.
                audio.comment = json.dumps({"transcript": (args.reference_text or "").strip()})
            draft.replace(directory / QWEN_BOUND_REFERENCE)
        except sf.LibsndfileError as exc:
            raise SystemExit(f"Could not save the reference WAV: {exc}") from exc
        finally:
            draft.unlink(missing_ok=True)
    else:
        model, _ = _load_spark(model_name, 1024)
        _save_speaker_tokens(directory, _encode_speaker(model.full_model, reference))
    print(f"Saved the default voice for {directory}.")


def train(args: argparse.Namespace) -> None:
    if sys.platform != "darwin" or not os.uname().machine == "arm64":
        raise SystemExit("MLX voice training requires Apple silicon running macOS")
    try:
        from mlx_tune import FastTTSModel, TTSSFTTrainer, TTSSFTConfig, TTSDataCollator
    except ImportError as exc:
        raise SystemExit("Install dependencies with: pip install -e .") from exc
    manifest = Path(args.manifest).expanduser()
    rows = _read_manifest(manifest)
    training = [dict(audio=r["audio"], text=r["text"]) for r in rows if r.get("split") == "train"]
    if not training:
        raise SystemExit(f"No training clips in {manifest}. Prepare the recordings again to rebuild the split.")
    model_name, family = _selected_base(args.model, args.resume)
    output = Path(args.output).expanduser()
    output.mkdir(parents=True, exist_ok=True)
    model, tokenizer = _load_training_base(model_name, family, args.max_seq_length)
    if args.resume:
        _load_adapter(model, args.resume)
    else:
        FastTTSModel.get_peft_model(model, r=args.rank, lora_alpha=args.rank, target_modules=LORA_TARGETS)
    sample_rate = 24_000 if family == "qwen3_tts" else SAMPLE_RATE
    speaker_tokens = _encode_speaker(model.full_model, training[0]["audio"]) if family == "spark" else None
    prompt_audio, prompt_text = training[0]["audio"], training[0]["text"]
    if family == "qwen3_tts" and args.resume:
        saved_audio, saved_text = _saved_qwen_reference(args.resume)
        if saved_audio:
            prompt_audio, prompt_text = saved_audio, saved_text

    def save_voice(directory):
        if speaker_tokens is not None:
            _save_speaker_tokens(directory, speaker_tokens)
            return
        config = directory / "adapter_config.json"
        metadata = json.loads(config.read_text(encoding="utf-8"))
        metadata["base_family"] = family
        config.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        reference = directory / QWEN_REFERENCE_AUDIO
        if Path(prompt_audio).resolve() != reference.resolve():
            shutil.copyfile(prompt_audio, reference)
        (directory / QWEN_REFERENCE_TEXT).write_text(prompt_text + "\n", encoding="utf-8")
    collator = TTSDataCollator(model=model, tokenizer=tokenizer, max_seq_length=args.max_seq_length)

    def collate_local_wavs(samples):
        batch = []
        for sample in samples:
            audio, rate = sf.read(sample["audio"], dtype="float32", always_2d=True)
            if rate != SAMPLE_RATE or not 3 * rate <= len(audio) <= 10 * rate:
                raise ValueError(f"Expected a 3–10 second 16 kHz WAV: {sample['audio']}")
            wave = audio.mean(axis=1)
            if sample_rate != rate:
                from scipy.signal import resample_poly

                wave = resample_poly(wave, 3, 2)
            batch.append({"text": sample["text"], "audio": {"array": wave, "sampling_rate": sample_rate}})
        return collator(batch)
    config_kwargs = dict(
        output_dir=str(output), per_device_train_batch_size=1,
        gradient_accumulation_steps=args.gradient_accumulation,
        learning_rate=args.learning_rate, max_steps=args.steps,
        logging_steps=1,
        sample_rate=sample_rate, train_on_completions=True,
        max_seq_length=args.max_seq_length,
    )
    trainer = TTSSFTTrainer(model=model, tokenizer=tokenizer, data_collator=collate_local_wavs, train_dataset=training, args=TTSSFTConfig(**config_kwargs))
    try:
        result = trainer.train()
    except KeyboardInterrupt:
        if model._lora_applied:
            path = output / "checkpoints" / "adapter-interrupted"
            model.save_pretrained(str(path))
            save_voice(path)
            print(f"\nAdapter checkpoint saved to {path}; resume with --resume {path}")
        raise SystemExit(130)
    adapter_dir = output / "final_adapter"
    model.save_pretrained(str(adapter_dir))
    save_voice(adapter_dir)
    save_voice(output / "adapters")
    (output / "run.json").write_text(json.dumps({"model": model_name, "base_family": family, "rank": model.lora_config["r"], "learning_rate": args.learning_rate, "gradient_accumulation": args.gradient_accumulation, "steps": args.steps, "train_clips": len(training), "metrics": result.metrics}, indent=2, default=str), encoding="utf-8")
    print(f"Adapter saved to {adapter_dir}")


def _load_for_inference(args, adapter):
    try:
        from mlx_tune import FastTTSModel
    except ImportError as exc:
        raise SystemExit("Install mlx-tune with audio support first") from exc
    model_name, family = _selected_base(args.model, adapter)
    model, _ = _load_training_base(model_name, family, args.max_seq_length)
    if adapter:
        _load_adapter(model, adapter)
    FastTTSModel.for_inference(model)
    return model.full_model


def _pronunciation_overrides(text, overrides):
    aliases = {"NASDAQ": "Nasdaq"}
    for override in overrides:
        term, separator, spoken = override.partition("=")
        term, spoken = term.strip(), spoken.strip()
        if not separator or not term or not spoken:
            raise ValueError("Write pronunciation overrides as TERM=spoken text.")
        aliases[term] = spoken
    terms = "|".join(re.escape(term) for term in sorted(aliases, key=len, reverse=True))
    return re.sub(rf"(?<!\w)(?:{terms})(?!\w)", lambda match: aliases[match[0]], text)


def _speech_segments(paragraph, limit):
    pending = []
    for sentence in re.split(r"(?<=[.!?])\s+|(?<=[.!?][\"”’'])\s+", paragraph.strip()):
        words = sentence.split()
        if not words:
            continue
        if pending and len(pending) + len(words) > limit:
            yield " ".join(pending)
            pending = []
        while len(words) > limit:
            # Leave enough words for the following chunk.
            cut = min(limit, (len(words) + 1) // 2)
            clauses = [
                index for index in range(8, min(limit, len(words) - 7) + 1)
                if words[index - 1].endswith((",", ";", ":", "—", "–"))
            ]
            if clauses:
                cut = min(clauses, key=lambda index: abs(index - cut))
            yield " ".join(words[:cut])
            words = words[cut:]
        pending.extend(words)
    if pending:
        yield " ".join(pending)


def _passage_segments(text, longer_phrases):
    limit = 36 if longer_phrases else 26
    for paragraph in re.split(r"\n[^\S\n]*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        segments = list(_speech_segments(" ".join(paragraph.split()), limit))
        for index, segment in enumerate(segments, 1):
            yield segment, index == len(segments)


def _join_speech(chunks, sample_rate):
    if len(chunks) == 1:
        return chunks[0][0]
    pieces = []
    frame = max(1, sample_rate // 100)
    margin = round(sample_rate * 0.04)
    for index, (audio, gap) in enumerate(chunks):
        # Only shorten quiet audio at the edges of separately generated clips.
        padded = np.pad(audio, (0, -len(audio) % frame))
        energy = np.sqrt(np.mean(padded.reshape(-1, frame) ** 2, axis=1))
        audible = np.flatnonzero(energy > max(0.0005, float(energy.max()) * 0.01))
        leading = trailing = 0
        if len(audible):
            leading = max(0, int(audible[0]) * frame - margin) if index else 0
            if index < len(chunks) - 1:
                trailing = max(0, len(audio) - (int(audible[-1]) + 1) * frame - margin)
        pieces.append(audio[leading : len(audio) - trailing])
        if index < len(chunks) - 1:
            pieces.append(np.zeros(round(sample_rate * gap), dtype=np.float32))
    return np.concatenate(pieces)


class SparkTokenLimitError(SystemExit):
    """Spark reached its configured semantic token limit for a text segment."""


def _generate_segment(spark, text, speaker, max_tokens, voice_tokens, reference_prefix=None):
    import mlx.core as mx
    from mlx_lm import stream_generate
    from mlx_lm.sample_utils import make_logits_processors, make_sampler

    tokenizer = spark.tokenizer
    if voice_tokens is None:
        prompt = spark.process_prompt_control(speaker or "male", "moderate", "moderate", text)
    else:
        global_tokens = "".join(f"<|bicodec_global_{token}|>" for token in voice_tokens)
        content = text if reference_prefix is None else f"{reference_prefix[0]} {text}"
        prompt = (
            f"<|task_tts|><|start_content|>{content}<|end_content|>"
            f"<|start_global_token|>{global_tokens}<|end_global_token|><|start_semantic_token|>"
        )
        if reference_prefix is not None:
            prompt += reference_prefix[1]
    sampler = make_sampler(temp=0.8, top_p=0.95, top_k=50)
    logits_processors = make_logits_processors(repetition_penalty=1.3, repetition_context_size=20)
    end_semantic = tokenizer.convert_tokens_to_ids("<|end_semantic_token|>")

    prompt_ids = tokenizer.encode(prompt, add_special_tokens=False)
    for _ in range(3):
        ids = []
        for result in stream_generate(
            spark.model, tokenizer, prompt=prompt_ids, max_tokens=max_tokens, sampler=sampler,
            logits_processors=logits_processors,
        ):
            if result.token == end_semantic:
                break
            ids.append(result.token)
        output = tokenizer.decode(ids, skip_special_tokens=False)
        speaker_ids = voice_tokens or [
            int(token) for token in re.findall(r"<\|bicodec_global_(\d+)\|>", output)
        ]
        speech_ids = [int(token) for token in re.findall(r"<\|bicodec_semantic_(\d+)\|>", output)]
        if len(speaker_ids) == SPEAKER_TOKEN_COUNT and speech_ids and len(ids) < max_tokens:
            audio = spark._audio_tokenizer.detokenize(
                mx.array([speaker_ids], dtype=mx.int32), mx.array([speech_ids], dtype=mx.int32),
            )
            return audio, speaker_ids
    if reference_prefix is not None:
        print("The transcript prompt did not generate complete speech. Retrying with the same reference audio alone.", flush=True)
        return _generate_segment(spark, text, speaker, max_tokens, voice_tokens)
    if len(ids) >= max_tokens:
        raise SparkTokenLimitError(
            f"Spark-TTS reached the token limit for {text!r}. Try shorter text or increase --max-tokens."
        )
    raise SystemExit(
        f"Spark-TTS could not finish the segment {text!r}. It generated "
        f"{len(speaker_ids)} of 32 speaker tokens and {len(speech_ids)} speech tokens. "
        "Try a different short reference clip with clear speech."
    )


def _recover_spoken_segment(spark, text, speaker, max_tokens, voice_tokens):
    print("Spark reached the token limit. Retrying this phrase.", flush=True)
    with _reduced_lora_strength(spark):
        try:
            return _generate_segment(spark, text, speaker, max_tokens, voice_tokens)
        except SparkTokenLimitError:
            parts = _split_text(text)
            if not parts:
                raise
        print("Retrying as two shorter phrases.", flush=True)
        chunks = []
        for part in parts:
            audio, voice_tokens = _generate_segment(spark, part, speaker, max_tokens, voice_tokens)
            chunks.append((np.asarray(audio).reshape(-1), 0.08))
        return _join_speech(chunks, spark.sample_rate), voice_tokens


@contextmanager
def _speech_output(output, sample_rate, keep_partial):
    chunks = []
    try:
        yield chunks
    except KeyboardInterrupt:
        if keep_partial and chunks:
            sf.write(output, _join_speech(chunks, sample_rate), sample_rate)
        raise
    sf.write(output, _join_speech(chunks, sample_rate), sample_rate)
    print(f"Wrote {output}")


def _write_speech(spark, text, output, *, reference=None, reference_text=None, speaker=None,
                  max_tokens=1250, voice_tokens=None, longer_phrases=False, speak_mode=False):
    segments = list(_passage_segments(text, longer_phrases))
    if not segments:
        raise SystemExit("Enter text to generate speech.")
    reference_prefix = None
    if reference:
        print("Encoding the reference audio", flush=True)
        global_ids, semantic_ids = spark._audio_tokenizer.tokenize(str(Path(reference).expanduser()))
        voice_tokens = _validate_speaker_tokens(np.asarray(global_ids).reshape(-1).tolist())
        if reference_text and reference_text.strip():
            semantic_tokens = "".join(
                f"<|bicodec_semantic_{token}|>" for token in np.asarray(semantic_ids).reshape(-1).tolist()
            )
            if semantic_tokens:
                reference_prefix = reference_text.strip(), semantic_tokens
    with _speech_output(output, spark.sample_rate, speak_mode) as chunks:
        for index, (segment, paragraph_end) in enumerate(segments, 1):
            print(f"Generating segment {index}/{len(segments)}", flush=True)
            try:
                audio, voice_tokens = _generate_segment(
                    spark, segment, speaker, max_tokens, voice_tokens, reference_prefix,
                )
            except SparkTokenLimitError:
                if not speak_mode:
                    raise
                audio, voice_tokens = _recover_spoken_segment(
                    spark, segment, speaker, max_tokens, voice_tokens,
                )
            waveform = np.asarray(audio).reshape(-1)
            if not waveform.size:
                raise SystemExit(f"Spark-TTS produced no audio for segment {index}. Try a longer generation limit.")
            sentence_end = segment.rstrip("\"”’'").endswith((".", "?", "!"))
            gap = 0.24 if paragraph_end else (0.12 if sentence_end else 0.04)
            chunks.append((waveform, gap))


def narrate(args):
    from .narration import render

    render(args, _load_for_inference, synthesize, _selected_base(None, args.adapter))


def synthesize(args: argparse.Namespace, model=None) -> None:
    if args.reference_text and not args.reference:
        raise SystemExit("--reference-text needs a matching --reference WAV.")
    try:
        text = _pronunciation_overrides(args.text, args.pronunciation)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    _, family = _selected_base(args.model, args.adapter)
    if family == "qwen3_tts":
        from .qwen_tts import write_qwen_speech

        if args.speaker:
            raise SystemExit("Qwen3-TTS Base uses a reference WAV for the voice.")
        reference, transcript = args.reference, args.reference_text
        if not reference and args.adapter:
            reference, transcript = _saved_qwen_reference(args.adapter)
        if not reference:
            raise SystemExit("Choose a reference WAV for Qwen3-TTS Base.")
        model = model if model is not None else _load_for_inference(args, args.adapter)
        write_qwen_speech(model, text, Path(args.output).expanduser(), reference=reference,
                          reference_text=transcript, max_tokens=args.max_tokens,
                          longer_phrases=args.longer_phrases, keep_partial=getattr(args, "command", None) == "speak")
        return
    voice_tokens = None
    if args.adapter and not args.reference and not args.speaker:
        voice_path = Path(args.adapter).expanduser() / SPEAKER_TOKEN_FILE
        if not voice_path.is_file():
            raise SystemExit(
                "This adapter has no saved speaker tokens. Supply --reference or run "
                "voiceu bind-voice ADAPTER_DIR REFERENCE.wav once."
            )
        voice_tokens = _validate_speaker_tokens(json.loads(voice_path.read_text(encoding="utf-8")))
    model = model if model is not None else _load_for_inference(args, args.adapter)
    _write_speech(model, text, Path(args.output).expanduser(),
                  reference=args.reference, reference_text=args.reference_text,
                  speaker=args.speaker, max_tokens=args.max_tokens, voice_tokens=voice_tokens,
                  longer_phrases=args.longer_phrases, speak_mode=getattr(args, "command", None) == "speak")


def evaluate(args: argparse.Namespace) -> None:
    manifest = _read_manifest(Path(args.manifest).expanduser())
    rows = [r for r in manifest if r.get("split") == "validation"]
    if not rows:
        raise SystemExit("No held-out validation rows in manifest")
    out = Path(args.output).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    reference = next((r for r in manifest if r.get("split") == "train"), None)
    if reference is None:
        raise SystemExit("Evaluation needs a training clip to use as the separate voice reference")
    if any(Path(row["audio"]).samefile(reference["audio"]) for row in rows):
        raise SystemExit("The voice reference must be separate from the held-out clips")
    comparisons = []
    for i, row in enumerate(rows):
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", row["text"][:32]).strip("_") or f"clip_{i}"
        comparisons.append({
            "text": row["text"], "reference": row["audio"], "voice_prompt": reference["audio"],
            "adapted": f"{i:04d}_{slug}_adapted.wav", "zero_shot": f"{i:04d}_{slug}_zero_shot.wav",
        })
    model_name, family = _selected_base(args.model, args.adapter)
    writer = _write_speech
    if family == "qwen3_tts":
        from .qwen_tts import write_qwen_speech

        writer = write_qwen_speech
    inference = argparse.Namespace(model=model_name, max_seq_length=args.max_seq_length)
    for name, adapter in (("adapted", args.adapter), ("zero_shot", None)):
        model = _load_for_inference(inference, adapter)
        for index, row in enumerate(comparisons, 1):
            print(f"Evaluating clip {index}/{len(comparisons)}: {name}", flush=True)
            writer(model, row["text"], out / row[name], reference=reference["audio"], reference_text=reference["text"])
        del model
    with (out / "comparisons.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(comparisons[0]))
        writer.writeheader()
        writer.writerows(comparisons)
    print(f"Wrote held-out comparison files to {out}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="voiceu", description="Local Spark-TTS fine-tuning and inference")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("bind-voice", help="Save a reference clip as an adapter’s default voice")
    b.add_argument("adapter")
    b.add_argument("reference")
    b.add_argument("--model", help="Override the base model recorded in the adapter config")
    b.add_argument("--reference-text", help="Transcript of the reference WAV for Qwen3-TTS")
    b.set_defaults(func=bind_voice)
    p = sub.add_parser("prepare", help="Segment recordings and transcribe clips locally with MLX Whisper")
    p.add_argument("input"); p.add_argument("output")
    p.add_argument("--clip-seconds", type=int, default=8); p.add_argument("--min-seconds", type=int, default=3)
    p.add_argument("--overlap", type=float, default=0.0); p.add_argument("--validation-percent", type=int, default=15)
    p.add_argument("--whisper-model", default=WHISPER_MODEL_ID)
    p.add_argument("--language"); p.add_argument("--no-transcribe", action="store_true")
    p.set_defaults(func=prepare)
    r = sub.add_parser("transcribe-reference", help="Convert a short reference recording and save its Whisper transcript")
    r.add_argument("input"); r.add_argument("output")
    r.add_argument("--whisper-model", default=WHISPER_MODEL_ID)
    r.add_argument("--language")
    r.set_defaults(func=transcribe_reference)
    t = sub.add_parser("train", help="Fine-tune Spark-TTS or Qwen3-TTS with MLX LoRA")
    t.add_argument("manifest"); t.add_argument("output")
    t.add_argument("--model", help="Base model ID or local folder (default: Spark-TTS, or the resumed adapter’s base)")
    t.add_argument("--rank", type=int, default=16)
    t.add_argument("--batch-size", type=int, default=1); t.add_argument("--learning-rate", type=float, default=2e-4)
    t.add_argument("--gradient-accumulation", type=int, default=4); t.add_argument("--steps", type=int, default=500)
    t.add_argument("--max-seq-length", type=int, default=1024)
    t.add_argument("--resume"); t.set_defaults(func=train)
    s = sub.add_parser("speak", help="Generate speech with a local model and optional adapter")
    s.add_argument("text"); s.add_argument("output"); s.add_argument("--model", help="Override the base model")
    s.add_argument("--adapter"); s.add_argument("--reference", help="Reference WAV for voice cloning")
    s.add_argument("--reference-text", help="Transcript of the reference WAV")
    s.add_argument("--pronunciation", action="append", default=[], metavar="TERM=SPOKEN",
                   help="Replace a term just for synthesis. Repeat to add more pronunciations.")
    s.add_argument("--longer-phrases", action="store_true", help="Generate longer phrases together for more context")
    s.add_argument("--speaker", choices=["male", "female"]); s.add_argument("--max-tokens", type=int, default=1250)
    s.add_argument("--max-seq-length", type=int, default=1024); s.set_defaults(func=synthesize)
    n = sub.add_parser("narrate", help="Render a Studio reading plan to numbered WAV files")
    n.add_argument("plan")
    n.add_argument("--cache", required=True)
    n.add_argument("--export", type=Path)
    n.add_argument("--split", action="store_true")
    n.add_argument("--workers", type=int, choices=(1, 2), default=1)
    n.add_argument("--adapter", required=True)
    n.set_defaults(func=narrate, model=None, max_seq_length=1024, max_tokens=1250,
                   reference=None, reference_text=None, speaker=None, pronunciation=[], longer_phrases=True)
    e = sub.add_parser("evaluate", help="Compare adapted and base zero-shot speech on held-out text")
    e.add_argument("manifest"); e.add_argument("adapter"); e.add_argument("output")
    e.add_argument("--model", help="Override the adapter’s base model")
    e.add_argument("--max-seq-length", type=int, default=1024); e.set_defaults(func=evaluate)
    from .singing import add_command as add_singing
    from .weight_space import add_command as add_weight_space

    add_weight_space(sub)
    add_singing(sub)
    args = parser.parse_args()
    if getattr(args, "batch_size", 1) != 1:
        parser.error("This 16 GB preset requires batch size 1")
    if args.command == "train" and min(args.rank, args.steps, args.gradient_accumulation, args.max_seq_length) < 1:
        parser.error("rank, steps, gradient accumulation and sequence length must be positive")
    if args.command == "prepare" and not (0 <= args.validation_percent < 100):
        parser.error("--validation-percent must be in [0, 100)")
    if args.command == "prepare" and not (0 <= args.overlap < 0.9):
        parser.error("--overlap must be in [0, 0.9)")
    if args.command == "prepare" and not (3 <= args.min_seconds <= args.clip_seconds <= 10):
        parser.error("clip lengths must satisfy 3 <= --min-seconds <= --clip-seconds <= 10")
    args.func(args)


if __name__ == "__main__":
    main()
