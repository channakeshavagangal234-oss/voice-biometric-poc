# VoiceGate — Local Voice Proof of Concept

A small, local proof of concept for the voice architecture in [ARCHITECTURE.md](ARCHITECTURE.md).

It enrolls one profile, checks a claimed user's voice with a placeholder liveness check, and returns a greeting only on a match. Everything runs on `127.0.0.1`. No cloud service is used.

## Run it

From the project folder:

```bash
python -m pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:8765>.

The server listens on loopback only. Stop it with `Ctrl+C`.

## Use it

1. **Enroll.** Tick both confirmations. Record the phrase three times. Wait for each sample to be checked. You can also choose an audio file instead of using the microphone.
2. **Verify.** After enrollment, tick the verification confirmation. Record the same phrase again. A match shows the greeting **"Welcome back, Amina."** and reads it aloud if the browser allows speech output. A failed check shows no greeting.
3. **Remove.** Use **Remove enrollment** to delete the active template. To reset the audit log and encryption key too, stop the server and delete the `data/` folder.

## What happens on the server

- The browser sends a mono 16 kHz, 16-bit WAV recording. Raw audio is processed in memory and is not saved.
- The quality gate checks speech length, clipping, and signal-to-noise ratio.
- The placeholder liveness check only reads the user's confirmation. It is not real liveness detection.
- A lightweight voice profile is built from long-term spectrum, average spectrum shape, pitch, and short-term spectral features.
- Verification compares the new profile with the three enrolled profiles. The mean weighted distance must be at or below the threshold.
- The greeting is built only after the template check, threshold check, placeholder liveness check, and audit write all pass.

The template is encrypted with Fernet before it is saved. Its key is in `data/secret.key`, so this protects a copied template file, not a person who can read the whole data folder. The audit log records decisions and scores but no audio, embeddings, or greeting text.

## Files

| Path | Purpose |
|---|---|
| `app.py` | Local HTTP server, session checks, policy, responder greeting, and API. |
| `voiceprint.py` | WAV decoding, quality gate, voice profile, and distance score. |
| `liveness.py` | Placeholder liveness check. |
| `store.py` | Encrypted template storage and JSON Lines audit log. |
| `static/` | Browser interface and recorder. |
| `tests/test_poc.py` | Self-contained tests with synthetic voice audio. |
| `tools/make_voice_samples.ps1` | Optional Windows helper that writes test WAV files with local text-to-speech voices. |

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `VOICE_POC_PORT` | `8765` | Local port on `127.0.0.1`. |
| `VOICE_POC_DATA_DIR` | `./data` | Folder for the key, template, and audit log. |
| `VOICE_MATCH_THRESHOLD` | `0.40` | Maximum accepted distance. A higher value accepts more attempts. |

Example: `VOICE_MATCH_THRESHOLD=0.38 python app.py`

The default threshold was checked on a small set of local synthetic voices. It is not calibrated for real people or microphones. Change it only after testing with your own recordings.

## Optional test audio on Windows

If you do not want to use a microphone, generate WAV files with the local Windows voices:

```bash
powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools/make_voice_samples.ps1 -OutDir test-audio
```

Use the file picker in the page:

- Enroll with `david_a.wav`, `david_b.wav`, and `david_c.wav`.
- Verify with `david_d.wav` for a match.
- Verify with `zira_d.wav` or `hazel_d.wav` for a no-match result.

The audio-file path skips microphone capture, so it is a test convenience, not a secure capture method.

## Tests

```bash
python -m unittest discover -s tests -v
```

The tests use generated speech-like signals. They cover enrollment, greeting-only-on-match, other-voice rejection, missing liveness confirmation, quality rejection, encrypted storage, audit contents, removal, damaged-template failure, and the HTTP flow.

## Limits

This is a demo, not an access-control product.

- The liveness check is a checkbox placeholder. A recording can pass.
- Matching uses hand-built spectral and pitch features, not a trained speaker embedding model or real speech recognition.
- There is one profile, no user authentication, no rate limit, no lockout, and no HTTPS.
- The browser asks the operating system for microphone access. Some systems still apply audio processing. The code requests unprocessed audio where the browser allows it.
- The audio-file path accepts any format the browser can decode and bypasses the microphone.

For a real system, follow the gates, model, liveness, security, and privacy controls in [ARCHITECTURE.md](ARCHITECTURE.md).
