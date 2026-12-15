# How streaming speech works in a book reader

Start with a listening question. Can you hear a narrator run out of breath even when the computer has a minute of audio ready? Yes. A recording can contain a breath, an awkward hesitation or the pitch of a sentence ending in the wrong place. The player can deliver that recording perfectly.

## Read this sentence twice

> If the last train leaves before we reach the station, we can still catch the bus.

First read the whole sentence. Next, cover everything after *reach* and say the visible words as a complete statement. Uncover the rest and continue. Even if you remove the silence between the two takes, **reach** may still sound too long or too final.

I passed those words through the [existing book splitter](../../voiceu/books.py#L94-L126) as one page and again as two simulated pages. These are the resulting text groups. No speech was generated.

```text
One page
[If the last train leaves before we reach the station, we can still catch the bus.]

Two pages
[If the last train leaves before we reach]
[the station, we can still catch the bus.]
```

The 36-word limit never comes into play here. The parser begins again on each page. This test establishes a possible place for the problem. It cannot establish where a specific recording went wrong.

## Four things people call streaming

| What arrives in pieces? | Example | Why it matters |
|---|---|---|
| Input text | A conversational assistant writes its answer word by word | A speech system may have to guess where the thought is going. An ebook already contains the upcoming words. |
| Speech tokens | A model predicts a sequence of numbers representing speech | These predictions still need decoding before anyone can hear them. |
| Waveform samples | A decoder releases short playable intervals while the model continues | A long thought can begin playing before generation finishes. |
| Finished recordings | Voiceu plays passage 1 while it generates passage 2 | The listener can start early, but each generation has its own context. |

The key distinction is between **where the model starts a new thought** and **where the player receives another piece of audio**. The second boundary can land in the middle of a vowel with no audible break if the samples are consecutive and arrive on time.

## Follow Mitra v3 through Spark

[Mitra v3's training record](../../runs/mitra_v3/run.json) identifies Spark-TTS 0.5B. [The Spark paper](https://arxiv.org/pdf/2503.01710#page=3) describes BiCodec, which separates speaker information into global tokens and represents the changing speech with 50 semantic tokens per second. In the paper's terminology, *single-stream* describes the token representation. It makes no promise about when a player receives sound.

1. [Voiceu supplies](../../voiceu/cli.py#L469-L491) the text of one segment and Mitra’s 32 saved global speaker tokens. The trained adapter stays loaded. The usual book path supplies no performance from the preceding sentence.
2. The language model predicts speech tokens in order. Each prediction can use earlier predictions in this request. A hypothetical six-second line corresponds to about 300 semantic tokens. That says how much sound they represent. Generation could take more or less than six seconds.
3. [The loop named stream_generate](../../voiceu/cli.py#L492-L510) collects those predictions. Once the segment is complete, Voiceu calls the audio decoder. The [installed BiCodec implementation](../../.venv/lib/python3.14/site-packages/mlx_audio/tts/models/spark/bicodec.py#L202-L223) combines the changing token representations with the speaker representation and reconstructs a waveform.
4. [Voiceu writes the WAV](../../voiceu/cli.py#L522-L551), [adjusts its edges](../../voiceu/narration.py#L21-L34), and [publishes the passage](../../voiceu/narration.py#L112-L145). The player can schedule it while the next passage is being produced.

Why can't we just decode every ten tokens independently? The [installed waveform generator](../../.venv/lib/python3.14/site-packages/mlx_audio/tts/models/spark/modules/encoder_decoder/wave_generator.py#L46-L66) includes centered convolutions. Near a cut, a decoder working on a short slice may see padding where the full decoder would see adjacent features. To deliver matching sound, a streaming design needs to account for that neighborhood. The exact amount of context required by this decoder has not been measured here.

## What to explore next

1. [How Qwen makes early waveform output possible](streaming-qwen.md) explains why 80 ms of sound, time to first audio, and the size of a packet are different quantities.
2. [How models preserve the rhythm of a thought](streaming-prosody.md) covers text lookahead, previous speech and overlapping acoustic windows. Start here for unnatural phrasing.
3. [How the browser schedules audio](streaming-playback.md) works through a real scheduling formula. Start here for intermittent stalls.

## A useful experiment with a finished reading

Replay the same few seconds once the next passage is ready. Use the same generated audio, since another generation can change the delivery. If the wait disappears, suspect audio availability. If the gap stays, listen for a change of pitch, stress or speed. A repeated pitch reset suggests a fresh performance. Steady delivery with a long quiet interval suggests timing or silence in the recording. These clues can coexist. An exported copy of the same audio also removes the live player from the comparison.
