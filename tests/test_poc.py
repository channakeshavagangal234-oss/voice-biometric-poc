"""Self-contained tests for the local voice proof of concept."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import ApiError, PocHTTPServer, VoicePocApp  # noqa: E402
from liveness import check_placeholder_liveness  # noqa: E402
from store import LocalStore, StoreError  # noqa: E402
from voiceprint import assess_quality, decode_wav, distance, extract_embedding  # noqa: E402

SR = 16000
GREETING = "Welcome back, Amina."


def _synth_samples(voice: str, variant: int, duration: float = 4.2) -> np.ndarray:
    """Build speech-like harmonic audio for two clearly different synthetic voices."""

    if voice == "a":
        f0 = 118.0
        formants = (720.0, 1220.0, 2550.0)
    else:
        f0 = 224.0
        formants = (520.0, 1780.0, 2880.0)

    t = np.arange(int(duration * SR)) / SR
    seeds = [0.0, 0.016, -0.014, 0.024, -0.021]
    f0_base = f0 * (1.0 + seeds[variant % len(seeds)])
    vibrato_phase = [0.0, 1.1, 2.3, 0.7, 1.8][variant % 5]
    role = [0.0, 0.6, 1.4, 2.0, 2.6][variant % 5]
    f0_inst = f0_base * (1.0 + 0.032 * np.sin(2 * np.pi * 4.7 * t + vibrato_phase) + 0.03 * (role / 2.6))
    phase = 2 * np.pi * np.cumsum(f0_inst) / SR

    signal = np.zeros_like(t)
    harmonic = 1
    while harmonic * f0_base < 4000:
        freq = harmonic * f0_base
        envelope = 0.08
        for center, width in zip(formants, (85.0, 125.0, 170.0)):
            envelope += np.exp(-0.5 * ((freq - center) / width) ** 2)
        amplitude = envelope / (harmonic**0.35)
        signal += amplitude * np.sin(harmonic * phase + 0.2 * harmonic * (variant + 1))
        harmonic += 1

    signal = signal / (np.sqrt(np.mean(signal**2)) + 1e-12) * 0.11
    syllable_rate = 2.7 + 0.13 * (variant % 5) + role * 0.08
    syllables = 0.38 + 0.62 * np.abs(np.sin(2 * np.pi * syllable_rate * t + 0.35 * variant))
    gate = ((t > 0.24) & (t < duration - 0.24)).astype(float)
    for start, end in ((1.12, 1.27), (2.52, 2.68), (3.45, 3.55)):
        gate = gate * (1.0 - ((t > start) & (t < end)))
    envelope = syllables * gate
    signal = signal * envelope

    noise = np.random.default_rng(100 + variant + (0 if voice == "a" else 50)).normal(0.0, 0.0007, len(t))
    return signal + noise


def wav_bytes(voice: str, variant: int) -> bytes:
    samples = _synth_samples(voice, variant)
    pcm = np.clip(np.round(samples * 32767.0), -32768, 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(SR)
        writer.writeframes(pcm.tobytes())
    return buffer.getvalue()


def silent_wav_bytes(seconds: float = 4.0) -> bytes:
    pcm = np.zeros(int(seconds * SR), dtype="<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(SR)
        writer.writeframes(pcm.tobytes())
    return buffer.getvalue()


class VoicePocTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory(prefix="voice-poc-test-")
        self.addCleanup(self.tempdir.cleanup)
        self.data_dir = Path(self.tempdir.name)
        self.app = VoicePocApp(self.data_dir, match_threshold=0.40)
        self.voice_a = [wav_bytes("a", index) for index in range(3)]
        self.voice_a_fresh = wav_bytes("a", 3)
        self.voice_b = wav_bytes("b", 0)

    def enroll_a(self) -> dict:
        result = {}
        for sample in self.voice_a:
            result = self.app.enroll_sample(sample, consent=True, live_confirmed=True)
        return result

    def read_audit(self) -> list[dict]:
        lines = (self.data_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def test_audio_fixture_is_usable_and_voices_are_separated(self) -> None:
        first = decode_wav(self.voice_a[0])
        report = assess_quality(first)
        self.assertTrue(report.passed, report)
        embedding_a = extract_embedding(first)
        embedding_a_fresh = extract_embedding(decode_wav(self.voice_a_fresh))
        embedding_b = extract_embedding(decode_wav(self.voice_b))
        self.assertEqual(embedding_a.shape, (87,))
        self.assertLess(distance(embedding_a, embedding_a_fresh), 0.40)
        self.assertGreater(distance(embedding_a, embedding_b), 0.40)

    def test_greeting_returns_only_after_every_gate_passes(self) -> None:
        early = self.app.verify(self.voice_a_fresh, claimed_user="amina", live_confirmed=True)
        self.assertEqual(early["result"], "not_enrolled")
        self.assertFalse(early["verified"])
        self.assertIsNone(early["reply_text"])

        first = self.app.enroll_sample(self.voice_a[0], consent=True, live_confirmed=True)
        second = self.app.enroll_sample(self.voice_a[1], consent=True, live_confirmed=True)
        third = self.app.enroll_sample(self.voice_a[2], consent=True, live_confirmed=True)
        self.assertEqual((first["pending_samples"], first["enrolled"]), (1, False))
        self.assertEqual((second["pending_samples"], second["enrolled"]), (2, False))
        self.assertTrue(third["enrolled"])
        self.assertTrue(self.app.status()["enrolled"])

        matched = self.app.verify(self.voice_a_fresh, claimed_user="amina", live_confirmed=True)
        self.assertEqual(matched["result"], "verified")
        self.assertTrue(matched["verified"])
        self.assertEqual(matched["reply_text"], GREETING)

        other_voice = self.app.verify(self.voice_b, claimed_user="amina", live_confirmed=True)
        self.assertEqual(other_voice["result"], "not_verified")
        self.assertFalse(other_voice["verified"])
        self.assertIsNone(other_voice["reply_text"])
        self.assertNotIn("Amina", other_voice["message"])

        not_live = self.app.verify(self.voice_a_fresh, claimed_user="amina", live_confirmed=False)
        self.assertFalse(not_live["verified"])
        self.assertIsNone(not_live["reply_text"])
        self.assertEqual(not_live["message"], other_voice["message"])

        wrong_claim = self.app.verify(self.voice_a_fresh, claimed_user="someone-else", live_confirmed=True)
        self.assertFalse(wrong_claim["verified"])
        self.assertIsNone(wrong_claim["reply_text"])

    def test_enrollment_checks_consent_liveness_quality_and_one_profile(self) -> None:
        with self.assertRaises(ApiError) as consent_error:
            self.app.enroll_sample(self.voice_a[0], consent=False, live_confirmed=True)
        self.assertEqual(consent_error.exception.code, "consent_required")

        with self.assertRaises(ApiError) as live_error:
            self.app.enroll_sample(self.voice_a[0], consent=True, live_confirmed=False)
        self.assertEqual(live_error.exception.code, "liveness_required")

        with self.assertRaises(ApiError) as quality_error:
            self.app.enroll_sample(silent_wav_bytes(), consent=True, live_confirmed=True)
        self.assertEqual(quality_error.exception.status, 422)
        self.assertEqual(quality_error.exception.code, "poor_quality")
        self.assertEqual(self.app.status()["pending_samples"], 0)

        self.enroll_a()
        with self.assertRaises(ApiError) as duplicate:
            self.app.enroll_sample(self.voice_a[0], consent=True, live_confirmed=True)
        self.assertEqual(duplicate.exception.status, 409)
        self.assertEqual(duplicate.exception.code, "already_enrolled")

    def test_placeholder_liveness_is_only_a_confirmation(self) -> None:
        passed = check_placeholder_liveness(True)
        failed = check_placeholder_liveness(False)
        self.assertTrue(passed.passed)
        self.assertEqual(passed.mode, "placeholder_confirmation")
        self.assertFalse(failed.passed)

    def test_template_is_encrypted_and_audit_excludes_voice_data(self) -> None:
        self.enroll_a()
        self.app.verify(self.voice_a_fresh, claimed_user="amina", live_confirmed=True)
        self.app.verify(self.voice_b, claimed_user="amina", live_confirmed=True)

        raw_template = (self.data_dir / "template.enc").read_bytes()
        for secret_text in (b"Amina", b"display_name", b"embeddings", b"RIFF", b"model_version"):
            self.assertNotIn(secret_text, raw_template)
        self.assertTrue((self.data_dir / "secret.key").exists())

        stored = LocalStore(self.data_dir).load_template()
        self.assertEqual(stored["state"], "ACTIVE")
        self.assertEqual(len(stored["embeddings"]), 3)

        events = self.read_audit()
        self.assertEqual(len(events), 5)
        for event in events:
            serialized = json.dumps(event)
            self.assertNotIn("embeddings", event)
            self.assertNotIn("WAV", serialized.upper())
            self.assertNotIn("Amina", serialized)
        self.assertEqual(events[3]["event"], "verification")
        self.assertEqual(events[3]["result"], "verified")
        self.assertEqual(events[3]["liveness_mode"], "placeholder_confirmation")
        self.assertIn("distance", events[3])
        self.assertLessEqual(events[3]["distance"], events[3]["threshold"])
        self.assertNotIn("reply_text", events[3])
        self.assertEqual(events[4]["result"], "not_verified")

    def test_remove_enrollment_removes_template_and_stops_greeting(self) -> None:
        self.enroll_a()
        removed = self.app.remove_enrollment()
        self.assertFalse(removed["enrolled"])
        self.assertFalse(self.app.status()["enrolled"])
        self.assertFalse((self.data_dir / "template.enc").exists())

        result = self.app.verify(self.voice_a_fresh, claimed_user="amina", live_confirmed=True)
        self.assertEqual(result["result"], "not_enrolled")
        self.assertIsNone(result["reply_text"])
        events = self.read_audit()
        self.assertEqual(events[-2]["event"], "enrollment_removed")
        self.assertEqual(events[-1]["event"], "verification")

    def test_damaged_template_fails_closed(self) -> None:
        self.enroll_a()
        (self.data_dir / "template.enc").write_bytes(b"not a valid encrypted template")
        with self.assertRaises(StoreError):
            VoicePocApp(self.data_dir, match_threshold=0.40)

    def test_http_flow_and_request_errors(self) -> None:
        server = PocHTTPServer(("127.0.0.1", 0), self.app)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{port}"

        def request(path: str, *, method: str = "GET", data: bytes | None = None,
                    headers: dict | None = None) -> tuple[int, dict]:
            req = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    return response.status, json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read().decode("utf-8"))

        status, payload = request("/api/status")
        self.assertEqual(status, 200)
        self.assertFalse(payload["enrolled"])

        # A missing media type is refused before the body is read.
        code, payload = request("/api/verify", method="POST", data=self.voice_a_fresh,
                                headers={"Content-Type": "text/plain", "X-Claimed-User": "amina"})
        self.assertEqual(code, 415)
        self.assertEqual(payload["error"], "unsupported_media_type")

        enroll_headers = {"Content-Type": "audio/wav", "X-Voice-Consent": "yes", "X-Live-Confirm": "yes"}
        for sample in self.voice_a:
            code, payload = request("/api/enrollment/samples", method="POST", data=sample, headers=enroll_headers)
            self.assertEqual(code, 200)
        self.assertTrue(payload["enrolled"])

        verify_headers = {"Content-Type": "audio/wav", "X-Claimed-User": "amina", "X-Live-Confirm": "yes"}
        code, payload = request("/api/verify", method="POST", data=self.voice_a_fresh, headers=verify_headers)
        self.assertEqual(code, 200)
        self.assertEqual(payload["result"], "verified")
        self.assertEqual(payload["reply_text"], GREETING)

        code, payload = request("/api/verify", method="POST", data=self.voice_b, headers=verify_headers)
        self.assertEqual(code, 200)
        self.assertEqual(payload["result"], "not_verified")
        self.assertIsNone(payload["reply_text"])

        code, payload = request("/api/verify", method="POST", data=self.voice_a_fresh,
                                headers={"Content-Type": "audio/wav", "X-Claimed-User": "amina",
                                         "X-Live-Confirm": "no"})
        self.assertEqual(code, 200)
        self.assertFalse(payload["verified"])
        self.assertIsNone(payload["reply_text"])

        code, payload = request("/api/enrollment", method="DELETE")
        self.assertEqual(code, 200)
        self.assertFalse(payload["enrolled"])


if __name__ == "__main__":
    unittest.main()
