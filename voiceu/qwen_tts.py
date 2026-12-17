"""Load Qwen3-TTS Base for talker LoRA training and reference-conditioned speech."""

from pathlib import Path

import numpy as np


def load_qwen(model_path: Path, model_name: str, max_seq_length: int):
    from mlx_audio.tts import load
    from mlx_tune.audio_profiles import TTS_PROFILES
    from mlx_tune.tts import TTSModelWrapper

    full_model = load(model_path, model_type="qwen3_tts")
    if full_model.config.tts_model_type != "base":
        raise SystemExit("Choose a Qwen3-TTS Base checkpoint.")
    tokenizer = full_model.tokenizer
    codec = full_model.speech_tokenizer
    if tokenizer is None or codec is None or not codec.has_encoder:
        raise SystemExit("The Qwen3-TTS checkpoint needs its text tokenizer and speech encoder.")
    if full_model.speaker_encoder is None:
        raise SystemExit("The Qwen3-TTS Base checkpoint is missing its speaker encoder.")

    profile = TTS_PROFILES["qwen3_tts"]
    model = TTSModelWrapper(
        model=full_model.talker,
        tokenizer=tokenizer,
        codec=codec,
        model_name=model_name,
        codec_model_name=None,
        max_seq_length=max_seq_length,
        start_token=profile.start_token,
        end_tokens=list(profile.end_tokens),
        audio_token_offset=profile.audio_token_offset,
        codebook_size=profile.codebook_size,
        profile=profile,
        full_model=full_model,
    )
    return model, tokenizer


def write_qwen_speech(model, text, output, *, reference=None, reference_text=None,
                      max_tokens=1250, longer_phrases=False, keep_partial=False):
    from mlx.core import float32
    from mlx_audio.utils import load_audio

    from .cli import _passage_segments, _speech_output

    segments = list(_passage_segments(text, longer_phrases))
    if not segments:
        raise SystemExit("Enter text to generate speech.")
    if not reference:
        raise SystemExit("Qwen3-TTS Base needs a reference WAV to condition the speaker.")

    sample_rate = model.sample_rate
    ref_audio = load_audio(str(Path(reference).expanduser()), sample_rate=sample_rate)
    ref_text = reference_text.strip() if reference_text else None
    with _speech_output(output, sample_rate, keep_partial) as chunks:
        for index, (segment, paragraph_end) in enumerate(segments, 1):
            print(f"Generating segment {index}/{len(segments)}", flush=True)
            pieces = []
            for result in model.generate(
                text=segment, ref_audio=ref_audio, ref_text=ref_text or None, max_tokens=max_tokens,
            ):
                if result.token_count >= max_tokens:
                    raise SystemExit(
                        f"Qwen3-TTS reached the token limit for segment {index}. Increase --max-tokens."
                    )
                pieces.append(np.asarray(result.audio.astype(float32)).reshape(-1))
            if not any(piece.size for piece in pieces):
                raise SystemExit(f"Qwen3-TTS produced no audio for segment {index}.")
            sentence_end = segment.rstrip("\"”’'").endswith((".", "?", "!"))
            gap = 0.24 if paragraph_end else (0.12 if sentence_end else 0.04)
            chunks.append((np.concatenate(pieces), gap))
