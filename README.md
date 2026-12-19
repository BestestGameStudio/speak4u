# Speak4U

Train a voice, generate speech, listen to books and dub video locally on an Apple silicon Mac.

## Install Speak4U

[Download Speak4U 1.0.2 for Apple silicon](https://github.com/BestestGameStudio/speak4u/releases/download/v1.0.2/Speak4U-1.0.2-macos-arm64.dmg)

Open the DMG and drag **Speak4U** into **Applications**.
On first launch, Speak4U downloads the matching
voice engine (about 550 MB) from GitHub, verifies its SHA-256 checksum and
installs Python, MLX and FFmpeg in `~/Library/Application Support/Speak4U/Engines/`.
Subsequent launches reuse the installed engine. Models download separately
on first use. With the engine and models cached, you can work offline.

If setup fails, choose **Retry** or use **Choose Archive…** to select the
`-engine.tar.gz` file from the same release. The app is ad hoc
signed and has not been notarized by Apple, so macOS may block a downloaded copy.

Your recordings, voices and output live in `~/Documents/Speak4U/` by default.
To reuse existing voices, select **Speak4U → Choose Workspace…**, choose
the folder that contains `runs/` and reopen the app.

## See it in action

These browser recordings use sample data and simulated jobs. Processing times are illustrative.

### Generate speech

Choose a model for pacing, pauses and intonation. Preview a reference clip
to choose who the voice sounds like, then type a message and generate speech.

![Selecting a reference, previewing audio and generating speech](docs/media/generate.gif)

### Listen to a book

Open a PDF or EPUB, pick a starting page and press **Read aloud**.
Follow the highlight as the narrator turns the pages.

![Narration highlighting passages across two illustrated pages](docs/media/listen.gif)

### Train a voice

Add recordings, prepare clips and follow the progress of a training run.

![Preparing clips and training a voice with sample recordings](docs/media/train.gif)

## Run the browser UI from source

On an Apple silicon Mac with Python 3.11 or newer and FFmpeg, run the following
from the checkout. The new UI serves local HTML, JavaScript and CSS directly.

```sh
make setup
make dev
```

Open [Speak4U](http://127.0.0.1:8766) for Train, Generate, Listen and Dub.
Use `make dev PORT=18766` for a different port or set `WORKSPACE` to an existing
folder. See the [UI guide](packages/training/README.md) for playback and saving.
`make ui` still starts the original Studio.

## Build and release

Run `make build` after setup to create the Python wheel, Apple silicon launcher
ZIP and `SHA256SUMS` in `dist/`. The wheel includes both UIs, the CLI and local
fonts. Recordings, models and generated audio stay in your workspace.

For the desktop build, install Xcode Command Line Tools and run the following
on Apple silicon after setup.

```sh
brew install uv ffmpeg
uv python install 3.14
make mac
```

This also builds the wheel and ZIP, creates `build/Speak4U.app` and adds the
DMG and matching engine archive to `dist/`. Launch `build/Speak4U.app`
to install the local engine before publication. The minimum macOS version depends on the bundled libraries.
Check it with `plutil -extract LSMinimumSystemVersion raw build/Speak4U.app/Contents/Info.plist`.

Run `make test` for the Python and JavaScript suites (Node 24 recommended).
`make release` builds all packages, runs the tests, checks the disk image and
signature, and launches the desktop UI and browser server in temporary workspaces.

The [release workflow](.github/workflows/release.yml) follows FontU's tag
convention. Set the version in `pyproject.toml`, commit the change and push
the matching tag on the intended release commit. For example, for version
`1.0.0`, run `git tag v1.0.0` followed by `git push origin v1.0.0`. This
publishes the DMG and its matching engine after the macOS job passes.
The optional launcher ZIP, Python wheel and checksums stay in the workflow artifacts. Reruns can resume a draft and leave published releases
alone. Manual workflow runs only build and verify the downloadable artifacts.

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

## Original Voiceu Studio

Run `make ui` and open [Voiceu Studio](http://127.0.0.1:8765). In **Generate**, choose a voice, enter text, and click **Generate speech**. In **Train → Add recordings**, select an existing folder or enter a new folder name. Upload audio files or click **Record with microphone** to capture up to 30 seconds. Preview your take and click **Save to recordings**. Studio saves the audio under `VoiceRecordings/` and selects the folder. Click **Prepare clips** to segment and transcribe it before training. Progress stays visible in either tab.

In **Train**, choose **Spark-TTS (0.5B)** or **Qwen3-TTS (0.6B Base)** under **Base model**. Enter a new run name and click **Train new adapter**. Resume and evaluation use the base model recorded with the selected adapter.

- `VoiceRecordings/<name>/` contains the source recordings.
- `data/<name>/` contains the prepared clips and transcript manifest.
- `references/` contains uploaded reference WAVs and their transcripts.
- `runs/` contains trained adapters and checkpoints.
- `output/` contains generated WAVs and evaluation results.

The server listens only on this Mac and runs one job at a time. Voiceu uses cached model weights when available and downloads missing files automatically. The **Stop** button interrupts a job and lets training save a checkpoint once LoRA is initialized. Use `make ui PORT=8766` if you need a different port.

## Dub a video

In Voiceu Studio, open **Dub**, upload a video up to 512 MiB, then choose **Auto detect** or specify 1–12 speakers before analysis. Speaker assignment is approximate; choosing a count can help when automatic grouping misses speakers. Add names or terms in the transcription hint to help recognition. Each speaker row reports its transcript line count and has a **Play sample** button for a representative original line (up to five seconds when available). Edit transcript text, speaker labels, and line timestamps, then assign saved voices and render. Edited or new line times are used as entered; lines must fit in the video and cannot overlap. Automatic transcript timing may borrow up to 0.4 seconds from the following gap. The original audio is completely replaced. The MP4 is saved under `output/dubs/<id>/dubbed.mp4`. Transcript edits and voice assignments are saved as a separate local draft and restored when the workspace restarts.

## Listen to a book

Run `make ui`, open [Voiceu Studio](http://127.0.0.1:8765), and select **Listen**. Choose a text PDF or unprotected EPUB, a saved voice (Mitra v3 by default when available), and an inclusive **From** and **Through** range. Press **Read aloud**. Select the same start and end for one page or chapter. PDF numbers count from the first physical page. EPUB sections follow reading order and use headings when available. Scans need OCR first.

Spark narration plans pauses across each paragraph, expands typographic ligatures and joins likely sentence continuations across consecutive selected PDF pages. A sentence spanning pages plays under its starting page. Separate page exports preserve the original page boundaries. EPUB chapters stay separate. For PDFs with missing character mappings, use a corrected copy.

The first passage plays when ready. If the browser blocks playback, press **Play**. Pause leaves generation running. The timeline and ±10 second buttons cover the audio generated so far, including earlier passages. If playback catches up, it waits for more audio. **Stop** cancels generation. Reloading the tab loses playback position.

Studio reuses matching passages for the same voice while the server stays open. Each new selection replaces the active reading. Studio keeps up to 512 MiB of older audio after each completed reading, in addition to the active audio. Exiting normally clears temporary audio and text.

Use **Select whole book** or choose a range, then **Save MP3** to create a permanent audiobook in `output/audiobooks/`. Choose **One MP3** or **MP3 per chapter or page**. Empty pages are skipped. Individual tracks are saved as each section finishes. A combined file is saved after the entire selection finishes. Leave Studio running and allow space for temporary WAV audio as well as the MP3s. Export streams finished passages to ffmpeg with libmp3lame while subsequent passages are generated. **Narration workers** controls synthesis for MP3 exports only. One worker uses less memory. Two workers generate distinct passages concurrently with separate model copies and preserve playback order. Both use the same GPU, so speed depends on the model and workload.

## Compatibility

The current mlx-tune project documents native MLX TTS fine-tuning for `mlx-community/Spark-TTS-0.5B-bf16`, including BiCodec at 16 kHz. Its Spark example uses LoRA rank 16, batch size 1, learning rate `2e-4`, and gradient accumulation 4. Spark-TTS's own repository provides inference code and says its training code is unreleased, so training here uses mlx-tune's independent MLX implementation. The model is 0.5B parameters, but 16 GB memory is shared by macOS and the GPU; close memory-heavy applications and start with short sequences and modest datasets.

Voiceu uses the MLX conversion of Qwen3-TTS 0.6B Base in bf16. Training applies LoRA to the talker and resamples the existing 16 kHz training clips to 24 kHz in memory. The first download is about 2.5 GB. [Qwen3-TTS Base MLX checkpoint](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16) · [mlx-tune Qwen3-TTS example](https://github.com/ARahim3/mlx-tune/blob/main/examples/20_qwen3_tts_finetuning.py)

## Install

Use a native Apple silicon Python environment on macOS. Install `ffmpeg` for M4A recordings and MLX Whisper, then install this project:

```sh
brew install ffmpeg
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e .
```

Voiceu downloads model weights on first use. Inference and training then run locally without API keys or external inference services. Keep the model caches on disk. On a 16 GB machine, load one model at a time.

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

To train Qwen3-TTS on the same prepared clips, select its checkpoint with `--model`.

```sh
voiceu train ./data/manifest.jsonl ./runs/voice-qwen --steps 200 \
  --model mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16
```

`make train` accepts the same checkpoint through `MODEL`. By default, training uses Spark-TTS 0.5B bf16, LoRA rank 16, batch size 1, learning rate `2e-4`, gradient accumulation 4, sequence length 1024, and 500 optimizer steps. Training and decoding use MLX on Apple silicon. Training saves the final adapter and run metadata in the output directory. Press Ctrl-C to save an adapter checkpoint under `checkpoints/`. Continue from its learned weights with:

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

New Spark adapters save speaker tokens from a training clip. Qwen3-TTS adapters save the reference WAV and transcript. `speak --adapter` loads the adapter’s base model and saved voice. To change it, choose a reference WAV in Studio and click **Save as this adapter’s default voice**. Studio returns to **Use saved adapter voice** after saving. Generate new speech to hear the change. You can also save a reference with the CLI:

```sh
voiceu bind-voice ./runs/voice-01/final_adapter ./voice-reference.wav
```

For a Qwen3-TTS adapter, you can include the clip’s transcript with `--reference-text`.

In Studio, open **Generate → Reference audio** to select a prepared clip, upload one, or record up to 30 seconds with your microphone. Click **Use and transcribe** after previewing a recording. Voiceu runs local Whisper, then selects the new WAV and fills **Reference transcript**. Select **Spark-TTS base model** for voice cloning without training. Correct the transcript to match the clip, or clear it to use the WAV alone. In the CLI, use `--reference` and optionally `--reference-text` to match a specific clip and its delivery. An inaccurate transcript can cut speech short.

`evaluate` uses the first training clip and its transcript as a voice prompt for both the adapted model and the zero-shot base model. It generates speech for each held-out transcript and indexes the original recording and both generated WAVs in `comparisons.csv` for listening comparisons. If the manifest has no validation clips, assign a separate source recording to validation before training.

## Privacy and local operation

The CLI processes recordings and model inference locally. The only network access required is obtaining dependencies and pretrained weights if they are not already cached. No audio is uploaded by this project. Transcripts and audio paths are stored in the local manifest.

For offline use, set `HF_HUB_OFFLINE=1` after downloading the models. You can pass a downloaded snapshot directory with `--model` for Spark or `--whisper-model` for Whisper.

## Make a short melody

Open **Singing** in Studio and choose a trained Spark-TTS adapter. In **Lyric phrases** mode, enter a line of lyrics, pick its note, and set its length in beats. Add another line to change pitch. **Load example** fills in the first two lines of “Twinkle, Twinkle, Little Star” at C4 and E4.

**Render singing** synthesizes each whole line with the selected adapter, then stretches its vowels at the target pitch. Consonants and pauses carry through the phrase. Download the result as a WAV.

Use **Individual notes** to write a note-by-note melody instead. The keyboard covers C3 through B4. Enter one syllable per note, insert rests, and preview the notes as tones. Use **Download MIDI** to take that score into a DAW.

To put several notes inside a connected lyric line, render a melody score with the CLI. Each line specifies the lyric, the number of syllables in each word, and one MIDI note per syllable. Voiceu generates the entire line with Spark, uses the score’s lyrics to find word timings with local Whisper, and retunes the voiced regions with short transitions between pitches.

```sh
HF_HUB_OFFLINE=1 .venv/bin/voiceu sing output/mitra-v3-twinkle-c3.wav \
  --adapter runs/mitra_v3/final_adapter \
  --score-file examples/twinkle-mitra.json --transpose -12
```

Leave out `--transpose -12` to use the pitches in the score. The octave-down version keeps the pitches closer to Mitra v3’s speaking range.

## Run a pitch discovery experiment

In Studio, open **Weight Space** to select an adapter and references, configure a pilot, and start or resume the experiment. The results show the ranked LoRA coordinates, held-out scores, and baseline and edited WAVs for each case.

New experiments measure median voiced pitch in semitones above 100 Hz. Earlier experiments retain their saved measurements. Inspect the checkpoint before generating audio.

```sh
HF_HUB_OFFLINE=1 .venv/bin/voiceu weight-space inspect runs/mitra_v3/final_adapter
```

Choose a clean reference clip from the target speaker. Use clips from separate source recordings of the same speaker for the holdout. You can pass `--holdout-reference` more than once. Use `--discovery-text` and `--holdout-text` twice each to replace the default short English sentences.

```sh
HF_HUB_OFFLINE=1 .venv/bin/voiceu weight-space run \
  runs/mitra_v3/final_adapter output/mitra-v3-pitch-new \
  --reference discovery.wav \
  --holdout-reference heldout-a.wav \
  --holdout-reference heldout-b.wav
```

Run the same command again to resume. The experiment verifies the input files, dependency versions, and settings against `plan.json`. Each completed measurement has a WAV and JSON record in `renders/`. A failed edited render has a JSON record with its error. Use a new output folder to change the settings or retry a failed edit. Running synthesis requires an Apple Silicon session with Metal access.

### Read the results

- `plan.json` specifies the model, the adapter tensors, the coordinate order, all discovery perturbations, and the text, reference, and seed for each case.
- `fit.json` ranks the measured coordinates by pitch effect. It gives paired deltas for the discovery cases, ridge coefficients, prediction error on reserved mixtures, and candidate pitch directions.
- `validation.json` reports the measured pitch changes at half and full strength. A direction passes the full-strength screen when both signs move pitch in opposite directions around the baseline and the paired effect reaches one semitone across all held-out cases. The report also counts cases with increasing response across strengths.
- `report.json` collects baseline repeat checks, held-out mixture prediction errors, failed renders, and directions that passed the acoustic screen.

With the rank-16 Mitra v3 checkpoint, the pilot uses 29 coordinates and 70 signed discovery perturbations. It tests each coordinate in both directions and reserves six pairs of mixed edits to check whether effects combine as predicted. Each probe uses the same text, global speaker tokens, generation settings, and seed as its matched unmodified-adapter baseline. Holdout samples use different sentences, recordings, and seeds.

A coordinate scales the contribution of trained LoRA components. The depth and projection coordinates act on all ranks within a layer band. Rank contrasts increase one saved component and decrease its neighbor across the adapted projections. The run adjusts only the in-memory LoRA B factors and restores them after each render. Rank indices are specific to the saved factorization, and the findings cover the tested coordinates and strengths.

Use a local Whisper audit to check whether a direction changed the words. Omit `--direction` to audit all full-strength directions.

```sh
HF_HUB_OFFLINE=1 .venv/bin/voiceu weight-space audit output/mitra-v3-pitch-new \
  --direction pitch_st
```

Model and measurement references. [Spark-TTS and BiCodec](https://arxiv.org/abs/2503.01710), [autocorrelation for pitch](https://www.fon.hum.uva.nl/paul/papers/Proceedings_1993.pdf).
