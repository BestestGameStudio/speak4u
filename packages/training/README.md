# Speak4U

## Install the Mac app

Open the DMG and drag **Speak4U** into **Applications**. On first launch,
Speak4U downloads and verifies the engine, including Python, MLX and FFmpeg.
The engine is cached for offline use. Models download on first use. The default workspace is
`~/Documents/Speak4U/`. To use existing voices, select **Speak4U → Choose
Workspace…**, choose the folder containing `runs/`, then reopen the app.

## Start from the optional browser launcher ZIP

Use an Apple silicon Mac with native Python 3.11 or newer and FFmpeg.
With Homebrew you can install both with `brew install python ffmpeg`.
Unzip the download and run `Start-Speak4U.command` from the extracted
folder. You can also run `bash Start-Speak4U.command` in Terminal.

The launcher installs dependencies on first use and opens the browser.
It stores its versioned Python environment in
`~/Library/Application Support/Speak4U/` and your recordings, adapters
and audio in `~/Documents/Speak4U/`. Set `SPEAK4U_WORKSPACE` to use
another folder. First use requires internet for dependencies and model
downloads. Keep Terminal open while using Speak4U. Press Control-C to stop.

## Start from the checkout

Run `make setup` once, then `make dev` from the repository root.
Open [Speak4U](http://127.0.0.1:8766). Use `make dev PORT=18766` to
choose another port or `make dev WORKSPACE=/path/to/folder` to select
another workspace. Each server has its own job queue, so avoid running
jobs against the same workspace from multiple servers at once.

Use the top-right dial to switch between Train, Generate, Listen and Dub. Click either side of
the knob, turn it, or use the readout and arrow keys. Switching modes keeps
your inputs in place. All four modes share one job slot.

## Generate

Choose a voice model for rhythm, intonation and pauses. Under Reference audio,
keep the saved speaker or select a WAV to change who the message sounds like.
The preview player plays the reference clip. Spark stores speaker tokens, so
its saved speaker has no clip to preview. Choosing a WAV leaves the saved
speaker unchanged.

Type a message and select Generate & play. The result is saved as a WAV in
`output/`. Use the result player to replay it or start playback manually if
the browser blocks autoplay. Stop generation keeps completed speech segments.
Save WAV downloads the result, including a partial result after stopping.

## Listen

Upload a PDF or EPUB up to 100 MB and choose a saved narrator. PyMuPDF
renders the pages locally, including illustrations. PDFs keep their layout.
EPUBs flow into pages sized for the reader. If a book cannot be rendered,
the reader tries a text preview. Click a rendered page to toggle zoom.
Use the arrows or enter a page number to jump.

The title display uses the book metadata or falls back to the filename.
Read aloud starts at the top of the displayed page. A highlight follows
the spoken passage and the preview turns pages automatically. Pages without
text can be viewed but need OCR for narration. Keep the tab open while
listening. Stop generation ends the job and keeps completed passages available
in the player. The square Stop key only rewinds playback. You can replay the
audio after it ends.

Save WAV writes all passages ready at that moment to `output/audiobooks/`
at the original speed and offers a download link. Save before starting a
new reading or closing the tab to keep the audio.

The player under the page shows the audio generated so far. Pause and resume
at the same position, drag the timeline or skip ten seconds in either direction.
Speed ranges from 0.5× to 2× and keeps the narrator’s pitch steady.

## Dub

Choose a video up to 512 MiB or open a saved project. For a new video, set
the speaker count or leave it on Auto, optionally enter names and vocabulary,
then select Analyze video. Review the transcript, adjust timings and assign
a saved voice to each speaker who needs generated dialogue. Edits save
automatically. Render dubbed video replaces the soundtrack with dialogue in the downloaded MP4.

### Record your own dialogue

Select a line and choose Record myself. Press Record to start a three-second
countdown. Read the line while the muted video plays. Recording stops at the
end of the line or when you press Stop. Each take can be up to five minutes.
Preview take plays your audio against the picture in the recording window.
Use take & next saves the WAV and opens the next line. On the last line,
Use take saves it and leaves the window open for review. Use the arrows
or line picker to revisit any line. Each line keeps its latest unsaved
take until you use it or close the window and confirm discarding it.

Play Timeline preview to hear saved takes in place of the original audio.
All other parts of the video keep their original sound, including lines set
to Generated. Play original and Play sample always use the source audio.
This preview requires no render. The exported MP4 still uses only dubbed dialogue.

Recorded lines have a red dot on the timeline. Choose My recording to preview
or retake a line. Generated switches back to the speaker’s assigned voice and
keeps the last take available. Rendering keeps the recording at its original
speed and cuts it at the line’s end. Shorter recordings leave silence.
Splitting a recorded line keeps its take on the first half only.

### Dialogue timeline

Scrub the ruler below the video, or focus it and press the arrow keys to move
50 ms at a time. Hold Shift for one-second jumps. Use + and − to zoom around
the playhead and Fit to show the whole video.

Lock timing starts on. Drag a line vertically to change its speaker without
changing either timestamp. You can still edit the words. Turn off Lock timing
to edit exact times, move a line between neighboring lines or split it. Drag an
edge to trim. Set start and Set end use the current video position. Split
divides the selected line at the playhead and estimates a word boundary from
the elapsed time. Review both halves before rendering. Dialogue cannot overlap
across tracks.

## Train

Choose a saved folder, add audio files or record takes. Review new audio
before starting. New takes are held in memory until Start training saves
them in a separate workspace folder. Advanced lets you change the base model and optimizer steps.
Apply keeps the changes for this session. The voice name maps to a new run under `runs/`.

Once audio uploads finish and the engine accepts the job, the tab can close.
Keep the Python server running. It prepares missing clips, verifies the resulting
manifest and trains under one job ID. Reopening the screen shows the active
stage or the most recent result. Stop cancels the whole job. Saved folders reuse prepared clips by
default. Selecting Rebuild clips and transcripts replaces that folder’s training
data when training starts. Transcript edits are lost. Original recordings stay intact.

The screen uses the existing local Apple silicon MLX backend. Model weights
may download on first use. No Python training logic lives in the components.
