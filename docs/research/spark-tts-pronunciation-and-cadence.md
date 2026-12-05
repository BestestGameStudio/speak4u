# Pronunciation and cadence in Spark-TTS

Keep the current adapter and saved speaker tokens as the baseline. Correct acronym readings before synthesis, then compare phrasing and delivery on the same text. A voice can sound like the right speaker while still reading a sentence with the wrong rhythm. Spark represents speaker attributes with global tokens and the speech itself with semantic tokens. [Spark-TTS paper, sections 3–4](https://arxiv.org/html/2503.01710v1#S3)

## Acronyms and other difficult words

- **Use spoken aliases.** W3C's pronunciation lexicon specifies written aliases for acronyms and difficult words, and NeMo places text normalization before TTS. For Spark, keep the original text in the UI and apply explicit aliases to the text sent to the model. Start with a small editable map, match whole terms, and avoid rewriting all uppercase words. Some are read as words, others as individual letters, and some vary by context. [W3C Pronunciation Lexicon, section 5.6](https://www.w3.org/TR/pronunciation-lexicon/) · [NeMo text normalization](https://docs.nvidia.com/nemo-framework/user-guide/25.02/nemotoolkit/nlp/text_normalization/wfst/wfst_text_normalization.html)
- **Try the smallest spelling change first.** Compare the original `NASDAQ` with `Nasdaq`, the exchange's own spelling, then try a phonetic alias such as `naz-dak` if needed. Neither alternative was tested here. For an initialism such as FBI, try `eff bee eye` in the middle of a sentence. Spelling it `F. B. I.` can hit Voiceu's punctuation-based sentence splitter. Pick the spelling by listening in context. The pronunciation target for Nasdaq is two syllables with stress on the first. [Nasdaq investor FAQ](https://ir.nasdaq.com/resources/investor-faqs) · [Cambridge pronunciation entry](https://dictionary.cambridge.org/pronunciation/english/nasdaq) · [Voiceu's splitter](../voiceu/cli.py)
- **Apply timing and pronunciation controls in Voiceu if we add them.** SSML defines `say-as`, `phoneme`, `break` and `prosody`, but Spark's released inference builds prompts from plain text and model-specific tokens. Sending SSML or IPA directly has no documented pronunciation or timing behavior. W3C's aliases are a useful design pattern even without implementing its XML format. [W3C SSML 1.1](https://www.w3.org/TR/speech-synthesis/) · [Spark inference and prompt builders](https://github.com/SparkAudio/Spark-TTS/blob/main/cli/SparkTTS.py)

## Pauses, tone, and cadence

### Fewer cuts, and inspect where the pauses occur

Voiceu groups sentences into chunks of up to 26 words and starts a fresh prediction for each. It then trims quiet audio at joins and inserts roughly 120 ms after sentence endings or 40 ms at other joins, in addition to any quiet edges it preserves. Each newline currently flushes the text buffer, including a single newline from pasted line wrapping. A hard word limit can also split a thought before it resolves. Given a known bad pause, first check whether it lines up with one of these cuts. [Voiceu's segmenter, joiner, and inference loop](../voiceu/cli.py)

**First cadence experiment:** treat single newlines as spaces when they represent wrapping, preserve blank lines as paragraph breaks, and compare the current chunking with one coherent paragraph or the largest group of complete phrases that fits the generation budget. Keep the same voice and sampler. Use the no-postprocessing versions to isolate the effect of splitting, then join identical chunks with and without edge trimming to isolate the effect of the joiner. Do not assume that larger inputs are always better: check that each condition completes the text without missing or repeating words and that it never hits the token cap unnoticed. ContextSpeech reports improved paragraph prosody in a different model that incorporates cross-sentence context, which supports testing this hypothesis but does not establish the best window for Spark. [ContextSpeech, Interspeech 2023](https://www.isca-archive.org/interspeech_2023/xiao23_interspeech.html)

### Try a delivery example from the same speaker

Spark's released cloning path accepts a reference WAV alone or the reference WAV paired with its transcript. With a transcript, it adds the reference's text and semantic audio tokens to the prompt and decodes the generated continuation. Voiceu's ordinary saved-voice path uses only the stored speaker tokens plus the target text. To test whether an acoustic example improves delivery, use an expressive clip of the same speaker, transcribe it exactly, and compare that WAV with and without its matching transcript. This isolates the benefit of the extra speech context while keeping the reference speaker fixed. Reference audio can influence more than the desired rhythm, so compare voice likeness as well. mlx-audio's maintainers reported that mismatched reference text could still cause early stops even after the cloning fix shipped in 0.6.5. [Spark reference prompt and decoder](https://github.com/SparkAudio/Spark-TTS/blob/main/cli/SparkTTS.py#L48-L100) · [mlx-audio cloning fix](https://github.com/Neywa-Labs/mlx-audio/pull/1140) · [mlx-audio 0.6.5 release](https://github.com/Neywa-Labs/mlx-audio/releases/tag/v0.6.5)

Current CLI experiment, using the same WAV for both variants and a transcript copied from that exact clip:

```sh
voiceu speak "$TEXT" output/reference-only.wav --adapter runs/mitra/final_adapter \
  --reference my-reference.wav
voiceu speak "$TEXT" output/reference-and-text.wav --adapter runs/mitra/final_adapter \
  --reference my-reference.wav --reference-text "$EXACT_REFERENCE_TRANSCRIPT"
```

A more involved follow-up is to carry the previous generated phrase's text and acoustic tokens forward while keeping the original speaker tokens fixed. Other models use acoustic context to improve delivery, and Spark has a reference-prefix prompt, but rolling generated context in this adapter is unverified. Watch for cumulative drift and repeated phrases before adopting it. [Spark reference prompt](https://github.com/SparkAudio/Spark-TTS/blob/main/cli/SparkTTS.py#L48-L100) · [Context-aware style prediction](https://arxiv.org/abs/2304.06359)

### Leave global speed, pitch, and retraining for later

Spark documents pitch and speed levels for its controllable voice creation path. The released code switches between that prompt and its reference-based cloning prompt. Those controls are not documented as independent, per-phrase controls for a fixed saved voice, so switching to controllable voice creation may change the voice that Spark generates. Voiceu also uses an explicit repetition penalty of 1.3 in its saved-voice sampling path, while official PyTorch inference does not pass one explicitly. A same-seed comparison of 1.0 and 1.3 is a reasonable follow-up if syllables disappear or words repeat. Keep it separate from the chunking and reference tests. [Spark-TTS paper, sections 4.1 and 6.3](https://arxiv.org/html/2503.01710v1) · [Spark inference parameters and prompt selection](https://github.com/SparkAudio/Spark-TTS/blob/main/cli/SparkTTS.py) · [Voiceu sampler](../voiceu/cli.py)

## Listening comparison

1. Start with the passage that exposed the issue, one technical sentence with several acronym types, and a short dialogue with a question followed by an emphatic line. Keep the existing adapter and text constant apart from the aliases under test.
2. Test aliases, longer coherent chunks, and reference conditioning separately. For sampler changes, use the same set of several seeds for each condition. For join changes, reuse the exact same generated chunks.
3. Listen without condition labels when possible. Judge pronunciation, unwanted pauses, emphasis or question intonation, and resemblance to the current voice separately. Log chunk boundaries and note whether each bad pause coincides with a join. Use local ASR to flag potentially skipped or repeated words, and review those flags by ear. ASR output does not establish cadence, perceived emotion, or correct acronym pronunciation.
4. Keep the changes that win on the same voice. Pronunciation aliases and chunking do not require retraining. Reference conditioning and sampler changes can be optional if the effect varies by passage.

This is a source review and an experiment plan. No new audio comparisons were run.
