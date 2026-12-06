"""Base-model presets and adapter family metadata shared by Studio and the CLI."""
from __future__ import annotations

import json
from pathlib import Path

SPARK_MODEL = "mlx-community/Spark-TTS-0.5B-bf16"
QWEN_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16"
TRAINING_MODELS = {
    SPARK_MODEL: "Spark-TTS (0.5B)",
    QWEN_MODEL: "Qwen3-TTS (0.6B Base)",
}
QWEN_REFERENCE_AUDIO = "reference.wav"
QWEN_REFERENCE_TEXT = "reference.txt"
QWEN_BOUND_REFERENCE = "bound_reference.wav"


def model_family(name):
    path = Path(name).expanduser()
    config = path / "config.json"
    if config.is_file():
        model_type = json.loads(config.read_text(encoding="utf-8")).get("model_type")
        if model_type == "qwen3_tts":
            return "qwen3_tts"
    normalized = str(name).lower().replace("_", "-")
    return "qwen3_tts" if "qwen3-tts" in normalized else "spark"


def adapter_config(directory):
    return json.loads((Path(directory).expanduser() / "adapter_config.json").read_text(encoding="utf-8"))


def adapter_family(directory):
    config = adapter_config(directory)
    return config.get("base_family") or model_family(config.get("model_name") or SPARK_MODEL)


def resolve_base(requested, adapter=None):
    if not adapter:
        name = requested or SPARK_MODEL
        return name, model_family(name)
    config = adapter_config(adapter)
    recorded = config.get("model_name") or SPARK_MODEL
    family = config.get("base_family") or model_family(recorded)
    if requested is not None and model_family(requested) != family:
        raise ValueError("The adapter must use a base model from its own model family.")
    return requested or recorded, family
