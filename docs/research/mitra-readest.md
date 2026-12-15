# Reading aloud with Mitra in Readest

## Local voices

Two candidates on this Mac already include the voice data needed for synthesis. Their local training records identify the required MLX base models.

- [Mitra v3](../../runs/mitra_v3/run.json) uses Spark-TTS 0.5B and stores speaker tokens in `final_adapter/speaker_tokens.json`.
- [Mitra Qwen 4](../../runs/mitra_qwen_4/run.json) uses Qwen3-TTS 0.6B Base and stores `final_adapter/reference.wav` and `reference.txt`.

[Voiceu synthesis](../../voiceu/cli.py#L554-L589) selects the matching model and saved speaker data. The adapter alone needs its base model. No additional training is required. To audition one voice from the project directory, use the [documented CLI](../../README.md#L91-L100).

```sh
.venv/bin/voiceu speak "It was a bright, cold day in April." output/mitra-reading.wav --adapter runs/mitra_v3/final_adapter
```

## Proposed local service

[Studio](../../voiceu/web.py#L558-L604) accepts jobs and [starts a subprocess](../../voiceu/web.py#L415). For interactive playback, keep one model and adapter loaded in a dedicated worker on loopback. Map a fixed voice name to the selected adapter, reuse the [existing synthesis functions](../../voiceu/cli.py#L554-L589), and return encoded audio directly. Keep the voice reference on the Mac.

Measure cold startup and warm generation separately. Compare generation time with audio duration over several consecutive passages and check how playback behaves after skipping ahead. Neither latency nor voice quality has been tested here.

## Readest setup once the service exists

The installed macOS app is 0.12.26. See the [versioned service editor](https://github.com/readest/readest/blob/v0.12.26/apps/readest-app/src/components/settings/CustomTTSServiceEditor.tsx) and [Readest setup guide](https://readest.com/docs/read-aloud#custom-tts-services). Custom services require Plus, Pro, or Full Customization.

In Settings → TTS → Custom TTS Services → Add TTS Service, use the following proposed values. Port 8766 keeps this separate from Studio on 8765.

| Field | Value |
|---|---|
| Name | Voiceu |
| Base URL | `http://127.0.0.1:8766/v1` |
| API key | Leave blank |
| Model | `mitra` |
| Voices | `Mitra` |
| Format | WAV |

Implement OpenAI-compatible `POST /v1/audio/speech` returning WAV bytes. Specifying Voices manually avoids needing a discovery endpoint. Use Test, enable the service, then select Mitra in Read Aloud. Verify sentence highlighting and try Offline Audio for a chapter if synthesis falls behind playback. Loopback assumes the reader and service run on the same computer.
