# voiceu

A local CLI for preparing personal speech recordings, fine-tuning Spark-TTS 0.5B with MLX LoRA, synthesizing speech, and producing held-out comparisons.

## Run with Make

Run `make` to see the shortcuts. The defaults use `VoiceRecordings/Mitra`, `data/Mitra`, and `runs/mitra`. Make uses the project's `.venv` directly. For a fresh checkout, install `ffmpeg` and run `make setup` first.

```sh
make speak TEXT="Hello from my Mac" OUT=hello.wav OFFLINE=1
make speak TEXT_FILE=script.txt OUT=reading.wav
make prepare VOICE=Mitra LANGUAGE=en CLIP_SECONDS=8
make train STEPS=200 RUN=runs/mitra-v2
make resume RUN=runs/mitra-v2 STEPS=50
make evaluate RUN=runs/mitra-v2
make args CMD=speak
```

Set `RUN` to a new directory for a separate training run. The default output for `make speak` is `output/Mitra.wav` for the Mitra voice. Use `TEXT_FILE` for long passages or text with shell punctuation. `make evaluate` needs validation clips in the manifest.

## Use the browser UI

Run `make ui` and open [Voiceu Studio](http://127.0.0.1:8765). In **Generate**, choose a voice, enter text, and click **Generate speech**. In **Train → Add recordings**, select an existing folder or enter a new folder name. Upload audio files or click **Record with microphone** to capture up to 30 seconds. Preview your take and click **Save to recordings**. Studio saves the audio under `VoiceRecordings/` and selects the folder. Click **Prepare clips** to segment and transcribe it before training. Progress stays visible in either tab.

- `VoiceRecordings/<name>/` contains the source recordings.
- `data/<name>/` contains the prepared clips and transcript manifest.
- `references/` contains uploaded reference WAVs and their transcripts.
- `runs/` contains trained adapters and checkpoints.
- `output/` contains generated WAVs and evaluation results.

The server listens only on this Mac and runs one job at a time. Voiceu uses cached model weights when available and downloads missing files automatically. The **Stop** button interrupts a job and lets training save a checkpoint once LoRA is initialized. Use `make ui PORT=8766` if you need a different port.

## Compatibility

The current mlx-tune project documents native MLX TTS fine-tuning for `mlx-community/Spark-TTS-0.5B-bf16`, including BiCodec at 16 kHz. Its Spark example uses LoRA rank 16, batch size 1, learning rate `2e-4`, and gradient accumulation 4. Spark-TTS's own repository provides inference code and says its training code is unreleased, so training here uses mlx-tune's independent MLX implementation. The model is 0.5B parameters, but 16 GB memory is shared by macOS and the GPU; close memory-heavy applications and start with short sequences and modest datasets.

References: [mlx-tune TTS support](https://github.com/ARahim3/mlx-tune#tts-fine-tuning), [Spark-TTS example](https://github.com/ARahim3/mlx-tune/blob/main/examples/15_spark_tts_finetuning.py), [Spark-TTS repository](https://github.com/SparkAudio/Spark-TTS).

## Install

Use a native Apple silicon Python environment on macOS. Install `ffmpeg` for M4A recordings and MLX Whisper, then install this project:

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

This creates mono 16 kHz PCM WAV clips of 8 seconds by default, ignores a short trailing fragment under 3 seconds, and transcribes each clip using local MLX Whisper. Clip length can be set between 3 and 10 seconds. Review and correct `data/manifest.jsonl` before training. Clips from one source recording stay together. A folder with one usable recording uses it for training. With two or more usable recordings and a nonzero validation percentage, preparation keeps at least one source for each split. Use `--no-transcribe` to prepare audio first and fill transcripts manually. Use `--language en` to set the Whisper language.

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

Resume restores the saved adapter configuration and weights and starts a fresh optimizer and step count. The `--steps` value is the number of optimizer steps for this invocation. Training reads each WAV as needed and sends it directly to the mlx-tune collator. This avoids the dataset serialization error with `datasets` 3.6.0 and `dill` 0.3.8 on Python 3.14.

## Synthesize and compare

```sh
voiceu speak "Your text to read aloud." ./speech.wav --adapter ./runs/voice-01/final_adapter
voiceu speak "Your text to read aloud." ./zero-shot.wav --reference ./voice-reference.wav
voiceu evaluate ./data/manifest.jsonl ./runs/voice-01/final_adapter ./runs/voice-01/evaluation
```

`speak` treats single line wraps as spaces and gives blank lines a longer pause. It groups short sentences, splits long sentences at clause boundaries when possible, and trims excess silence at joins. The `--max-tokens` limit applies to each segment.

In the **Generate** tab, open **Pronunciation and phrasing** to enter overrides such as `NASDAQ=naz-dak` or `FBI=eff bee eye`, one per line. These substitutions only affect the spoken text. By default, Voiceu sends `NASDAQ` as `Nasdaq`. Enable **Generate longer phrases together** to give the model more context across sentences. In the CLI, repeat `--pronunciation TERM=SPOKEN` for multiple terms and use `--longer-phrases` for longer chunks.

New adapters save speaker tokens from a training clip. When you run `speak --adapter`, Spark uses those tokens to keep the same voice throughout the passage. You can attach a voice to an older adapter once, using a clean clip from that speaker:

```sh
voiceu bind-voice ./runs/voice-01/final_adapter ./voice-reference.wav
```

In Studio, open **Generate → Reference audio** to select a prepared clip, upload one, or record up to 30 seconds with your microphone. Click **Use and transcribe** after previewing a recording. Voiceu runs local Whisper, then selects the new WAV and fills **Reference transcript**. Select **Spark-TTS base model** for voice cloning without training. Correct the transcript to match the clip, or clear it to use the WAV alone. In the CLI, use `--reference` and optionally `--reference-text` to match a specific clip and its delivery. An inaccurate transcript can cut speech short.

`evaluate` uses the first training clip and its transcript as a voice prompt for both the adapted model and the zero-shot base model. It generates speech for each held-out transcript and indexes the original recording and both generated WAVs in `comparisons.csv` for listening comparisons. If the manifest has no validation clips, assign a separate source recording to validation before training.

## Privacy and local operation

The CLI processes recordings and model inference locally. The only network access required is obtaining dependencies and pretrained weights if they are not already cached. No audio is uploaded by this project. Transcripts and audio paths are stored in the local manifest.

For offline use, set `HF_HUB_OFFLINE=1` after downloading the models. You can pass a downloaded snapshot directory with `--model` for Spark or `--whisper-model` for Whisper.
