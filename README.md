# voiceu

A local CLI for preparing personal speech recordings, fine-tuning Spark-TTS 0.5B with MLX LoRA, synthesizing speech, and producing held-out comparisons.

## Compatibility

The current mlx-tune project documents native MLX TTS fine-tuning for `mlx-community/Spark-TTS-0.5B-bf16`, including BiCodec at 16 kHz. Its Spark example uses LoRA rank 16, batch size 1, learning rate `2e-4`, and gradient accumulation 4. Spark-TTS's own repository provides inference code and says its training code is unreleased, so training here uses mlx-tune's independent MLX implementation. The model is 0.5B parameters, but 16 GB memory is shared by macOS and the GPU; close memory-heavy applications and start with short sequences and modest datasets.

References: [mlx-tune TTS support](https://github.com/ARahim3/mlx-tune#tts-fine-tuning), [Spark-TTS example](https://github.com/ARahim3/mlx-tune/blob/main/examples/15_spark_tts_finetuning.py), [Spark-TTS repository](https://github.com/SparkAudio/Spark-TTS).

## Install

Use a native Apple silicon Python environment on macOS. Install `ffmpeg` for audio formats supported by mlx-whisper, then install this project:

```sh
brew install ffmpeg
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
```

The first model use needs the model files to be present locally. mlx-whisper and Spark-TTS weights can be downloaded once, then inference and training run locally without API keys or external inference services. Keep model caches on disk; do not load Whisper and Spark-TTS simultaneously on a 16 GB machine.

## Prepare recordings

```sh
voiceu prepare ~/VoiceRecordings ./data
```

This creates mono 16 kHz PCM WAV clips of 8 seconds by default, ignores a short trailing fragment under 3 seconds, and transcribes each clip using local MLX Whisper. Clip length can be set between 3 and 10 seconds. Review and correct `data/manifest.jsonl` before training; Whisper output is a draft. Validation split is stable by source recording, so clips from one recording cannot leak across training and validation. Use `--no-transcribe` to prepare audio first and fill transcripts manually. Use `--language en` to set the Whisper language.

```sh
voiceu prepare ~/VoiceRecordings ./data --clip-seconds 8 --min-seconds 3 --language en
```

## Train

```sh
voiceu train ./data/manifest.jsonl ./runs/voice-01 --steps 500
```

Defaults: Spark-TTS 0.5B bf16, LoRA rank 16, batch size 1, learning rate `2e-4`, gradient accumulation 4, sequence length 1024, and 500 optimizer steps. Training and model decoding use MLX on Apple silicon. Training writes the final adapter and run metadata under the output directory. Press Ctrl-C to save an adapter checkpoint under `checkpoints/`; continue from its learned adapter weights with:

```sh
voiceu train ./data/manifest.jsonl ./runs/voice-01 --steps 500 --resume ./runs/voice-01/checkpoints/adapter-interrupted
```

Resume restores adapter weights but starts a fresh optimizer state and step schedule. mlx-tune's published Spark example shows adapter saving, not optimizer-state checkpoint restoration. The `--steps` value is the number of steps for this invocation.

## Synthesize and compare

```sh
voiceu speak "Your text to read aloud." ./speech.wav --adapter ./runs/voice-01/final_adapter
voiceu speak "Your text to read aloud." ./base.wav
voiceu evaluate ./data/manifest.jsonl ./runs/voice-01/final_adapter ./runs/voice-01/evaluation
```

`evaluate` generates adapted and base-model outputs for held-out transcripts, then writes a `comparisons.csv` index. The documented mlx-tune Spark inference interface accepts text and a speaker label, but does not expose prompt-audio conditioning. Therefore this CLI cannot yet produce a true reference-audio zero-shot cloning baseline; `--reference` is reserved and fails clearly instead of implying reference conditioning occurred. Compare the generated WAV files by listening; this first version does not claim an automatic perceptual score.

## Privacy and local operation

The CLI processes recordings and model inference locally. The only network access required is obtaining dependencies and pretrained weights if they are not already cached. No audio is uploaded by this project. Transcripts and audio paths are stored in the local manifest.
