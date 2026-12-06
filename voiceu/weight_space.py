"""Run a local paired perturbation experiment on a Spark-TTS LoRA adapter."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import random
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path

import numpy as np
import soundfile as sf

from .cli import (
    SPARK_FILES, WHISPER_FILES, WHISPER_MODEL_ID, _generate_segment, _load_for_inference,
    _model_path, _transcribe, _validate_speaker_tokens,
)
from .models import adapter_family, model_family
from .weight_analysis import fit, trial_plan, validate
from .weight_features import SCALES, InvalidAudio, measure, words
from .weight_model import Adapter, coordinates, inventory

DISCOVERY = ("The window was open.", "Did you hear the rain?")
HOLDOUT = ("Please bring the kettle inside.", "Why did the lantern go out?")


def add_command(subcommands):
    command = subcommands.add_parser("weight-space", help="Inspect or probe a Spark LoRA checkpoint")
    steps = command.add_subparsers(dest="weight_step", required=True)
    inspect = steps.add_parser("inspect", help="List architecture, LoRA tensors, and probe coordinates")
    run = steps.add_parser("run", help="Run or resume the paired experiment")
    for parser in (inspect, run):
        parser.add_argument("adapter", type=Path)
        parser.add_argument("--model", help="Override the base model in the adapter config")
    inspect.set_defaults(func=inspect_checkpoint)
    run.add_argument("output", type=Path)
    run.add_argument("--reference", required=True, type=Path, help="Discovery reference WAV")
    run.add_argument("--holdout-reference", required=True, type=Path, action="append",
                     help="Held-out reference WAV from another recording. Repeat to add recordings.")
    run.add_argument("--discovery-text", action="append", help="Replace the default discovery sentences")
    run.add_argument("--holdout-text", action="append", help="Replace the default held-out sentences")
    run.add_argument("--seed", type=int, default=123)
    run.add_argument("--step", type=float, default=0.75, help="Fractional LoRA component gain per unit probe")
    run.add_argument("--ridge", type=float, default=0.15)
    run.add_argument("--collateral", type=float, default=2.0)
    run.add_argument("--max-tokens", type=int, default=400)
    run.set_defaults(func=run_experiment)
    audit = steps.add_parser("audit", help="Check held-out speech against the input text with local Whisper")
    audit.add_argument("output", type=Path)
    audit.add_argument("--direction", action="append", help="Limit checks to named full-strength directions")
    audit.add_argument("--whisper-model", default=WHISPER_MODEL_ID)
    audit.add_argument("--language", default="en")
    audit.set_defaults(func=audit_transcripts)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    part = path.with_suffix(".json.part")
    part.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    part.replace(path)


def checkpoint(args):
    path = args.adapter.expanduser().resolve()
    if adapter_family(path) != "spark" or (args.model and model_family(args.model) != "spark"):
        raise SystemExit("Weight Space currently uses Spark-TTS adapters.")
    config = load_json(path / "adapter_config.json")
    model = _model_path(args.model or config["model_name"], SPARK_FILES)
    modules = inventory(path / "adapters.safetensors")
    architecture = load_json(model / "config.json")
    core = architecture.get("text_config", architecture)
    return path, model, {
        "architecture": {key: core[key] for key in (
            "model_type", "architectures", "num_hidden_layers", "hidden_size",
            "num_attention_heads", "num_key_value_heads", "intermediate_size", "vocab_size",
        ) if key in core},
        "adapter_config": config,
        "modules": modules,
        "coordinates": coordinates(modules),
    }


def inspect_checkpoint(args):
    path, model, structure = checkpoint(args)
    print(json.dumps({"adapter": str(path), "base_model": str(model), **structure}, indent=2))


def plan_cases(args):
    discovery_text = [text.strip() for text in (args.discovery_text or DISCOVERY)]
    holdout_text = [text.strip() for text in (args.holdout_text or HOLDOUT)]
    normalized = [{" ".join(text.lower().split()).strip(".?!") for text in texts}
                  for texts in (discovery_text, holdout_text)]
    if (any("" in group or len(group) < 2 or len(group) != len(texts)
            for group, texts in zip(normalized, (discovery_text, holdout_text)))
            or normalized[0] & normalized[1]):
        raise ValueError("Use at least two distinct sentences per split, with no shared sentences")
    paths = [p.expanduser().resolve() for p in [args.reference, *args.holdout_reference]]
    references = {str(path): digest(path) for path in paths}
    if len(set(references.values())) != len(paths):
        raise ValueError("Each reference must be a different recording from discovery and other holdouts")
    cases = {}
    for split, texts, refs, offset in (
        ("discovery", discovery_text, paths[:1], 0),
        ("holdout", holdout_text, paths[1:], 10_000),
    ):
        cases[split] = [
            {"id": f"{split}-{index + 1:02d}-{ref + 1:02d}", "text": text,
             "reference": str(path), "seed": (args.seed + offset + index) % 2**32}
            for index, text in enumerate(texts) for ref, path in enumerate(refs)
        ]
    return cases, references


class Renderer:
    def __init__(self, out, plan):
        import mlx.core as mx

        self.out, self.plan, self.mx = out, plan, mx
        self.spark = _load_for_inference(
            argparse.Namespace(model=plan["base_model"], max_seq_length=1024), plan["adapter"],
        )
        self.adapter = Adapter(self.spark.model, plan["modules"], plan["coordinates"])
        self.tokenizer = self.spark._audio_tokenizer
        self.references = {}
        self.zeros = np.zeros(len(plan["coordinates"]))
        self.pitch_only = set(plan["feature_scales"]) == {"pitch_st"}

    def embedding(self, wave, rate):
        from math import gcd
        from scipy.signal import resample_poly

        target = self.tokenizer.config["sample_rate"]
        if rate != target:
            divisor = gcd(target, rate)
            wave = resample_poly(wave, target // divisor, rate // divisor)
        codec = self.tokenizer.model
        mel = codec.get_mel_spectrogram(self.mx.array(wave[None, :], dtype=self.mx.float32))
        value = np.asarray(codec.speaker_encoder.speaker_encoder(mel), dtype=np.float64).reshape(-1)
        return value / max(np.linalg.norm(value), 1e-12)

    def reference(self, path):
        if path not in self.references:
            wav, rate = sf.read(path, dtype="float32", always_2d=True)
            _, _, trimmed = measure(wav[:, 0], rate, "", pitch_only=self.pitch_only)
            _, ref_wave = self.tokenizer.process_audio(path)
            codec = self.tokenizer.model
            mel = codec.get_mel_spectrogram(self.mx.array(ref_wave))
            tokens = codec.speaker_encoder.tokenize(mel)
            ids = _validate_speaker_tokens(np.asarray(tokens).reshape(-1).tolist())
            self.references[path] = ids, None if self.pitch_only else self.embedding(trimmed, rate)
        return self.references[path]

    def render(self, case, name, weights, baseline=None):
        folder = self.out / "renders" / case["id"]
        folder.mkdir(parents=True, exist_ok=True)
        audio, record = folder / f"{name}.wav", folder / f"{name}.json"
        weights = np.asarray(weights)
        baseline_hash = baseline["audio_sha256"] if baseline else None
        if record.exists():
            result = load_json(record)
            if (result["weights"] == weights.tolist()
                    and result.get("baseline_sha256", baseline_hash) == baseline_hash):
                if "error" in result or (audio.exists() and result["audio_sha256"] == digest(audio)):
                    return result
        print(f"{case['id']} {name}", flush=True)
        tokens, reference_embedding = self.reference(case["reference"])
        mx = self.mx
        rate = self.spark.sample_rate
        result = {"case": case["id"], "trial": name, "weights": weights.tolist(),
                  "baseline_sha256": baseline_hash}
        try:
            with self.adapter.perturb(weights):
                random.seed(case["seed"])
                np.random.seed(case["seed"])
                mx.random.seed(case["seed"])
                generated, _ = _generate_segment(
                    self.spark, case["text"], None, self.plan["max_tokens"], tokens,
                )
                wave = np.asarray(generated, dtype=np.float32).reshape(-1)
            features, quality, trimmed = measure(wave, rate, case["text"], pitch_only=self.pitch_only)
        except (SystemExit, InvalidAudio) as exc:
            if not np.any(weights):
                raise
            audio.unlink(missing_ok=True)
            result.update(error=str(exc), delta=dict.fromkeys(self.plan["feature_scales"]))
            save_json(record, result)
            return result
        if reference_embedding is not None:
            features["speaker_cosine"] = float(np.clip(self.embedding(trimmed, rate) @ reference_embedding, -1, 1))
        part = audio.with_suffix(".wav.part")
        sf.write(part, wave, rate, format="WAV", subtype="FLOAT")
        part.replace(audio)
        result.update({
            "features": features,
            "quality": quality, "audio": str(audio.relative_to(self.out)), "audio_sha256": digest(audio),
        })
        result["delta"] = {
            key: (value - baseline["features"][key]
                  if value is not None and baseline["features"][key] is not None else None)
            for key, value in features.items()
        } if baseline else {key: 0.0 if value is not None else None for key, value in features.items()}
        save_json(record, result)
        return result

    def baseline(self, case):
        base = self.render(case, "baseline", self.zeros)
        repeat = self.render(case, "baseline-repeat", self.zeros, base)
        # Float WAV containers can carry different creation timestamps.
        wave, rate = sf.read(self.out / base["audio"], dtype="float32")
        other, other_rate = sf.read(self.out / repeat["audio"], dtype="float32")
        return {**base, "repeat_delta": repeat["delta"],
                "repeat_identical": rate == other_rate and np.array_equal(wave, other)}

    def paired(self, case, name, weights, baseline):
        return [self.render(case, f"{name}-{sign}", np.asarray(weights) * multiplier, baseline)
                for sign, multiplier in (("plus", 1), ("minus", -1))]


def experiment_plan(args, adapter, model, structure, feature_scales):
    if (not 0 < args.step <= 1 or not np.isfinite(args.ridge) or args.ridge <= 0
            or not np.isfinite(args.collateral) or args.collateral < 0
            or args.max_tokens < 1 or not 0 <= args.seed < 2**32):
        raise ValueError("Use 0 < step <= 1, positive ridge and max-tokens, nonnegative collateral, and a 32-bit seed")
    cases, references = plan_cases(args)
    probes = trial_plan(len(structure["coordinates"]), args.step, args.seed)
    config_paths = ("config.json", "tokenizer.json", "tokenizer_config.json",
                    "audio_tokenizer_config.yaml", "BiCodec/config.yaml",
                    "wav2vec2-large-xlsr-53/config.json", "wav2vec2-large-xlsr-53/preprocessor_config.json")
    model_paths = {model / path for path in config_paths if (model / path).is_file()}
    model_paths.update(model.rglob("*.safetensors"))
    return {
        "schema": 1, "adapter": str(adapter), "base_model": str(model), **structure,
        "adapter_sha256": digest(adapter / "adapters.safetensors"),
        "base_model_sha256": {str(p.relative_to(model)): digest(p) for p in sorted(model_paths)},
        "references_sha256": references,
        "versions": {package: version(package) for package in (
            "mlx", "mlx-lm", "mlx-audio", "mlx-tune", "numpy", "scipy", "soundfile",
        )},
        "cases": cases, "probes": probes, "seed": args.seed, "step": args.step, "ridge": args.ridge,
        "collateral": args.collateral, "max_tokens": args.max_tokens, "feature_scales": feature_scales,
    }


def execute(out, plan):
    renderer = Renderer(out, plan)
    discovery = plan["cases"]["discovery"]
    holdout = plan["cases"]["holdout"]
    baseline = {case["id"]: renderer.baseline(case) for case in discovery}
    probes = plan["probes"]
    observations = [
        renderer.paired(case, probe["id"], probe["weights"], baseline[case["id"]])
        for probe in probes for case in discovery
    ]
    scales = plan["feature_scales"]
    analysis = fit(probes, observations, plan["coordinates"], plan["step"], plan["ridge"], plan["collateral"], scales)
    save_json(out / "fit.json", analysis)

    baseline.update({case["id"]: renderer.baseline(case) for case in holdout})
    validation = {}
    failed = sum("error" in record for pair in observations for record in pair)
    for name, direction in analysis["directions"].items():
        pairs = []
        for case in holdout:
            for label, dose in (("half", 0.5), ("full", 1)):
                plus, minus = renderer.paired(
                    case, f"{name}-{label}", np.array(direction["weights"]) * dose, baseline[case["id"]],
                )
                failed += sum("error" in record for record in (plus, minus))
                pairs.append((case["id"], dose, plus, minus))
        target = direction.get("target", name)
        validation[name] = {
            "target": target, **validate(target, pairs, [baseline[case_id] for case_id, *_ in pairs], scales),
        }
    save_json(out / "validation.json", validation)
    report = {
        "discovery_perturbations": len(probes) * 2,
        "discovery_cases": len(discovery),
        "holdout_cases": len(holdout),
        "failed_renders": failed,
        "baseline_repeats": {k: {"identical": v["repeat_identical"], "delta": v["repeat_delta"]}
                             for k, v in baseline.items()},
        "mixture_test": analysis["mixture_test"],
        "passed_acoustic_screen": [name for name, result in validation.items() if result["passes_acoustic_screen"]],
    }
    save_json(out / "report.json", report)
    print(json.dumps(report, indent=2))


@contextmanager
def experiment_lock(out):
    with (out / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(f"An experiment is already writing to {out}") from None
        yield


def run_experiment(args):
    adapter, model, structure = checkpoint(args)
    out = args.output.expanduser().resolve()
    if out.is_relative_to(adapter) or out.is_relative_to(model):
        raise ValueError("Choose an output folder outside the adapter and base model")
    out.mkdir(parents=True, exist_ok=True)
    with experiment_lock(out):
        manifest = out / "plan.json"
        saved = load_json(manifest) if manifest.exists() else None
        scales = saved["feature_scales"] if saved else {"pitch_st": SCALES["pitch_st"]}
        plan = experiment_plan(args, adapter, model, structure, scales)
        if saved is not None and saved != plan:
            raise SystemExit("Experiment inputs changed. Use a new output folder or restore the original inputs.")
        if not manifest.exists():
            if {p.name for p in out.iterdir()} - {".lock", "plan.json.part"}:
                raise SystemExit("Choose an empty experiment output directory.")
            save_json(manifest, plan)
        execute(out, plan)


def audit_transcripts(args):
    out = args.output.expanduser().resolve()
    with experiment_lock(out):
        execute_audit(out, args)


def execute_audit(out, args):
    if not (out / "report.json").is_file():
        raise SystemExit("Finish the weight-space experiment before auditing its audio.")
    plan = load_json(out / "plan.json")
    directions = load_json(out / "fit.json")["directions"]
    selected = list(dict.fromkeys(args.direction or directions))
    if set(selected) - directions.keys():
        raise ValueError("Select existing direction names from fit.json")
    model = str(_model_path(args.whisper_model, WHISPER_FILES))
    rows = []
    trials = ["baseline", *(f"{name}-full-{sign}" for name in selected for sign in ("plus", "minus"))]
    for case in plan["cases"]["holdout"]:
        expected = words(case["text"])
        for trial in trials:
            record = load_json(out / "renders" / case["id"] / f"{trial}.json")
            row = {"case": case["id"], "trial": trial, "expected": case["text"]}
            if "error" in record:
                rows.append({**row, "error": record["error"]})
                continue
            transcript = _transcribe(out / record["audio"], model, args.language)
            spoken = words(transcript)
            rows.append({
                **row, "audio": record["audio"], "audio_sha256": record["audio_sha256"],
                "transcript": transcript, "exact_words": expected == spoken,
                "recognized_wpm": 60 * len(spoken) / record["quality"]["speech_seconds"],
            })
    suffix = "" if not args.direction else "-" + "-".join(selected)
    dest = out / f"transcript-audit{suffix}.json"
    save_json(dest, {"whisper_model": model, "language": args.language, "rows": rows})
    print(f"Wrote transcript audit to {dest}")
