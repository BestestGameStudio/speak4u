# How Qwen3-TTS can speak before a sentence ends

Imagine reading “If you leave now, you’ll catch the train.” The player can receive several packets of audio during “If you leave now” while the model continues the same sentence. If a reader instead sends “If you leave now” as a complete request, the voice may sound finished before “you’ll catch the train” begins. Both approaches can keep the speakers busy. Only the first preserves a single generation across that boundary.

## From words to a waveform

1. **Two tracks.** Text tokens and preceding speech information feed the same language model. It predicts the next slice of speech as it advances. The two tracks are text and audio. They share context within the utterance. [Qwen3-TTS report, Figure 3 and §3.1](https://arxiv.org/html/2601.15621v1#S3.SS1)
2. **One slice.** The model called 12Hz actually uses 12.5 frames per second. Each frame spans 80 ms of sound. The main model predicts one code representing speech content. A smaller predictor supplies 15 codes refining the acoustics. All 16 describe the same 80 ms. [Report, §§2–3](https://arxiv.org/html/2601.15621v1#S2)
3. **Sound now.** A causal decoder converts completed frames into waveform samples using current and past information. It can begin with one frame. The 0.6B research benchmark reports 93 ms of model time plus 4 ms decoding for the first packet at concurrency one. Those 97 ms describe elapsed time in that experiment. The 80 ms above describes the duration heard. Neither measures Studio startup on this Mac. [Report, latency table](https://arxiv.org/html/2601.15621v1#S3)

## Three different interfaces

- **Qwen’s reference Python wrapper.** The voice-cloning function takes complete text, waits for the generated codes, decodes and returns waveforms. Its input simulation flag alone cannot deliver live audio. [Official wrapper](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/inference/qwen3_tts_model.py#L535-L576)
- **Installed MLX Audio 0.6.5.** Its generator accepts a string and supports incremental audio output. Streaming defaults off. When enabled with the default two-second interval, it collects 25 codec frames per full packet. In the reference-audio-plus-transcript path, the decoder starts with context from the reference and keeps state between packets. This helps the waveform join smoothly within that call. [Local defaults](../../.venv/lib/python3.14/site-packages/mlx_audio/tts/models/qwen3_tts/qwen3_tts.py#L1151-L1166) · [Reference path](../../.venv/lib/python3.14/site-packages/mlx_audio/tts/models/qwen3_tts/qwen3_tts.py#L2308-L2320) · [Packet delivery](../../.venv/lib/python3.14/site-packages/mlx_audio/tts/models/qwen3_tts/qwen3_tts.py#L2404-L2458)
- **Voiceu’s Qwen path.** Each segment gets its own generation call. Voiceu collects the results and writes a complete WAV before announcing a passage. Simply switching on the generator’s streaming flag would still leave that collection step. [Voiceu synthesis](../../voiceu/qwen_tts.py#L42-L77) · [Passage delivery](../../voiceu/narration.py#L130-L138)

## What the listener can distinguish

A few seconds of prepared audio can absorb timing fluctuations. If a pitch drop, breath or unnatural pause repeats at exactly the same point in an exported MP3, that feature is already in the audio. Investigate phrase boundaries, the model’s intonation and [silence adjustment](../../voiceu/narration.py#L21-L36). If only live playback stalls, check whether the next packet was available on time. This is a diagnostic distinction, not a listening test. Mitra v3 uses Spark, so the Qwen timings apply only to the Qwen alternative.
