# Train a voice or dub a video

From the repository root, use the existing Voiceu virtual environment.

```sh
.venv/bin/python -m packages.training
```

Open [the training screen](http://127.0.0.1:8766). Use `--port` to choose
another port or `--workspace` to select another workspace. The original
Studio launcher is unchanged. Each server has its own job queue, so avoid
running jobs against the same workspace in both at once.

Use the top-right dial to switch between Train and Dub. Click either side of
the knob, turn it, or use the readout and arrow keys. Switching modes keeps
your inputs in place. Training and dubbing share a single job slot.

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
Preview take plays your audio against the picture. Use take saves the WAV
in the local project. Cancel discards a new take.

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
