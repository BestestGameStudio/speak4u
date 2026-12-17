# Train a voice

From the repository root, use the existing Voiceu virtual environment.

```sh
.venv/bin/python -m packages.training
```

Open [the training screen](http://127.0.0.1:8766). Use `--port` to choose
another port or `--workspace` to select another workspace. The original
Studio launcher is unchanged. Each server has its own job queue, so avoid
running jobs against the same workspace in both at once.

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
