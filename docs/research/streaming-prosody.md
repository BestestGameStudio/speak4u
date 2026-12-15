# Why a buffered audiobook can still sound choppy

Try reading this aloud twice, first stopping at the vertical line, then looking through it.

> When the train finally reached the station | the platform was empty.

If you treat *station* as the end of a statement, you might stretch its last syllable, let your pitch fall, and take a breath. Now imagine deleting the breath. The pitch fall and stretched vowel are still there. **Prosody** is the pattern of pitch, timing, stress and pauses that tells us how the words fit together.

For a book, the narrator can see the whole sentence before speaking. We can distinguish how much text the model sees, how much audio it produces at a time, and how much finished audio the player holds. Only the last quantity is the playback buffer.

## Three ways a model can preserve continuity

| Technique | What crosses the boundary | What to listen for |
|---|---|---|
| Text lookahead | Words after the word being spoken | Does *station* sound like the thought continues? |
| Context from the past | A representation of earlier text and speech | Does the speaker keep the same rhythm and expressive tone? |
| Acoustic overlap | Two waveform estimates for the same short interval | Is there a click or rough edge at the join? |

**Lookahead.** Imagine speaking *station* while already seeing *the platform*. In [Ma et al., Incremental Text-to-Speech Synthesis](https://aclanthology.org/2020.findings-emnlp.346/), the system could use a little future context before committing the next output. In their English and Chinese experiments, one or two words of delay gave naturalness close to full-sentence synthesis. That's a result for those systems. It doesn't establish an ideal chunk length for Mitra. A book already provides the future words, so waiting for someone to type them costs nothing.

**Past context.** [ContextSpeech](https://www.isca-archive.org/interspeech_2023/xiao23_interspeech.pdf) retained internal representations from earlier segments in the text encoder and speech decoder. This gives a new sentence information about how the previous one unfolded. A speaker reference answers “Whose voice is this?” The preceding speech also helps answer “How were they saying it?” Reusing a finished WAV and reusing this internal state serve different purposes.

**Overlap.** [S5-TTS](https://www.isca-archive.org/interspeech_2026/du26_interspeech.pdf) combines word-level lookahead with a two-codec-frame overlap during waveform decoding. The two decodes cover a shared stretch of speech. A crossfade gradually shifts the balance from one estimate to the other. Fading unrelated end and start syllables together could obscure words. Even a perfect waveform join cannot go back and change an earlier misplaced emphasis.

## Where this matters for Mitra

[Voiceu splits text](../../voiceu/books.py#L94-L128) into sections, paragraphs and groups of up to 36 words. It prefers sentence endings and falls back to other breaks. The outer section boundary still matters. A physical PDF page can end in the middle of the example sentence. [The reader](../../voiceu/narration.py#L60-L107) calls synthesis separately for each passage. [Spark generation](../../voiceu/cli.py#L469-L550) uses voice conditioning but receives no upcoming passage or narration history from the book reader.

[The pacing step](../../voiceu/narration.py#L21-L35) measures loudness in 10 ms windows and targets about 220 ms after the last detected active frame for sentence endings and 80 ms otherwise. It can also keep up to 40 ms of quiet before the next passage. Those numbers describe edge processing, not the full perceived pause. The model can already have slowed down before the edge. This is a plausible source of a repeated cadence, not a diagnosis of an unheard recording.

## A listening experiment

Compare the same generated passage during playback and after it is fully buffered. Keep the audio identical, since rerendering can change the delivery.

- A gap that disappears on replay suggests the player ran out of audio.
- A gap at exactly the same word on every replay suggests timing in the rendered speech. Listen for vowel lengthening or a pitch reset even when the silence itself is short.
- A sharp tick suggests an acoustic join. Check whether the tick is also in the export.

Try the comparison with a full paragraph. [Clark et al.](https://www.isca-archive.org/ssw_2019/clark19_ssw.pdf) studied how listening context affects evaluation of long-form speech. Hearing each sentence on its own can hide a repeated restart that stands out in a paragraph.
