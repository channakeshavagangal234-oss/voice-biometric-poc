"""Local HTTP server for the VoiceGate proof of concept.

Run with:  python app.py
Open:      http://127.0.0.1:8765

The server binds to the loopback address only. It keeps one user profile,
stores an encrypted voice template, writes a small audit log, and returns a
greeting only after every check passes.
"""

from __future__ import annotations

import json
import logging
import math
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

from liveness import check_placeholder_liveness
from store import LocalStore, StoreError, utc_now
from voiceprint import (
    DEFAULT_MATCH_THRESHOLD,
    EMBEDDING_DIM,
    MODEL_VERSION,
    PIPELINE_VERSION,
    FeatureError,
    InvalidAudio,
    assess_quality,
    decode_wav,
    extract_embedding,
    template_distance,
)

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DEFAULT_PORT = 8765
MAX_BODY_BYTES = 2_000_000
SAMPLES_REQUIRED = 3
POLICY_VERSION = "poc-policy-v1"
CONSENT_VERSION = "poc-consent-v1"
USER = {"id": "amina", "name": "Amina"}

QUALITY_MESSAGES = {
    "too_short": "The recording is too short. Speak the whole phrase, then press stop.",
    "not_enough_speech": "I could not hear enough speech. Speak the phrase clearly, then press stop.",
    "clipped": "The audio is too loud and distorted. Move back from the microphone and try again.",
    "too_noisy": "There is too much background noise. Move to a quieter place and try again.",
}

STATIC_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "recorder-worklet.js": "text/javascript; charset=utf-8",
    "favicon.svg": "image/svg+xml",
}
STATIC_FILES = {"/": "index.html", "/static/styles.css": "styles.css", "/static/app.js": "app.js",
                "/static/recorder-worklet.js": "recorder-worklet.js", "/static/favicon.svg": "favicon.svg"}
WAV_CONTENT_TYPES = {"audio/wav", "audio/x-wav", "audio/wave"}

logger = logging.getLogger("voice_poc")


class ApiError(Exception):
    """An error with a safe, client-facing message."""

    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}

    def payload(self) -> dict:
        return {"error": self.code, "message": self.message, **self.extra}


class VoicePocApp:
    """Core logic, separate from HTTP so it can be tested directly."""

    def __init__(self, data_dir: Path | str, match_threshold: float = DEFAULT_MATCH_THRESHOLD,
                 store: LocalStore | None = None):
        threshold = float(match_threshold)
        if not math.isfinite(threshold) or not 0.05 <= threshold <= 1.5:
            raise ValueError("match_threshold must be between 0.05 and 1.5")
        self.match_threshold = threshold
        self.store = store or LocalStore(Path(data_dir))
        self._lock = threading.RLock()
        self._pending: list[np.ndarray] = []
        self._template = self._validate_template(self.store.load_template())

    def _validate_template(self, template: dict | None) -> dict | None:
        if template is None:
            return None
        if template.get("user_id") != USER["id"]:
            raise StoreError("The saved voice template belongs to another profile.")
        if template.get("model_version") != MODEL_VERSION or template.get("pipeline_version") != PIPELINE_VERSION:
            raise StoreError("The saved voice template uses a different model. Remove the data folder and enroll again.")
        embeddings = template.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != SAMPLES_REQUIRED:
            raise StoreError("The saved voice template is incomplete.")
        for vector in embeddings:
            if not isinstance(vector, list) or len(vector) != EMBEDDING_DIM:
                raise StoreError("The saved voice template has an unexpected format.")
            if not all(isinstance(value, (int, float)) and math.isfinite(float(value)) for value in vector):
                raise StoreError("The saved voice template has an invalid value.")
        return template

    def _audit(self, event: dict, failure_message: str = "The local audit log could not be written. No action was taken.") -> None:
        try:
            self.store.append_audit(event)
        except StoreError as exc:
            logger.error("Audit write failed: %s", exc)
            raise ApiError(503, "unavailable", failure_message) from exc

    def status(self) -> dict:
        with self._lock:
            return {
                "user": dict(USER),
                "enrolled": self._template is not None,
                "pending_samples": len(self._pending),
                "samples_required": SAMPLES_REQUIRED,
                "features": {
                    "model": MODEL_VERSION,
                    "liveness_mode": "placeholder_confirmation",
                    "max_recording_seconds": 8,
                },
            }

    def enroll_sample(self, wav_bytes: bytes, *, consent: bool, live_confirmed: bool) -> dict:
        with self._lock:
            if self._template is not None:
                raise ApiError(409, "already_enrolled", "A voice is already enrolled. Remove it before enrolling again.")
            if not consent:
                raise ApiError(403, "consent_required", "Consent is required before enrollment.")
            if not live_confirmed:
                raise ApiError(403, "liveness_required", "Confirm that this is your live voice before enrollment.")

            try:
                samples = decode_wav(wav_bytes)
            except InvalidAudio as exc:
                raise ApiError(400, "invalid_audio", str(exc)) from exc

            quality = assess_quality(samples)
            if not quality.passed:
                self._audit({
                    "event": "enrollment_sample_rejected",
                    "result": "rejected",
                    "reason": quality.reason,
                    "quality": quality.metrics(),
                    "model_version": MODEL_VERSION,
                    "pipeline_version": PIPELINE_VERSION,
                })
                raise ApiError(
                    422,
                    "poor_quality",
                    QUALITY_MESSAGES.get(quality.reason or "", "The recording was not clear enough. Try again."),
                    {"accepted": False, "pending_samples": len(self._pending),
                     "samples_required": SAMPLES_REQUIRED, "reason": quality.reason},
                )

            try:
                embedding = extract_embedding(samples)
            except FeatureError as exc:
                self._audit({
                    "event": "enrollment_sample_rejected",
                    "result": "rejected",
                    "reason": "not_enough_speech",
                    "quality": quality.metrics(),
                    "model_version": MODEL_VERSION,
                    "pipeline_version": PIPELINE_VERSION,
                })
                raise ApiError(
                    422,
                    "poor_quality",
                    QUALITY_MESSAGES["not_enough_speech"],
                    {"accepted": False, "pending_samples": len(self._pending),
                     "samples_required": SAMPLES_REQUIRED, "reason": "not_enough_speech"},
                ) from exc

            self._pending.append(embedding)
            pending_count = len(self._pending)

            if pending_count < SAMPLES_REQUIRED:
                event = {
                    "event": "enrollment_sample_accepted",
                    "result": "accepted",
                    "pending_samples": pending_count,
                    "quality": quality.metrics(),
                    "model_version": MODEL_VERSION,
                    "pipeline_version": PIPELINE_VERSION,
                }
                try:
                    self._audit(event)
                except ApiError:
                    self._pending.pop()
                    raise
                return {
                    "accepted": True,
                    "enrolled": False,
                    "pending_samples": pending_count,
                    "samples_required": SAMPLES_REQUIRED,
                    "message": f"Sample {pending_count} of {SAMPLES_REQUIRED} accepted.",
                }

            template_id = "tpl_" + secrets.token_hex(8)
            template = {
                "template_id": template_id,
                "user_id": USER["id"],
                "display_name": USER["name"],
                "state": "ACTIVE",
                "embeddings": [vector.tolist() for vector in self._pending],
                "model_version": MODEL_VERSION,
                "pipeline_version": PIPELINE_VERSION,
                "consent_version": CONSENT_VERSION,
                "created_at": utc_now(),
            }
            try:
                self.store.save_template(template)
            except StoreError as exc:
                logger.error("Template save failed: %s", exc)
                self._pending.pop()
                raise ApiError(503, "unavailable", "The voice template could not be saved. No action was taken.") from exc

            previous_template = self._template
            previous_pending = list(self._pending)
            self._template = template
            self._pending = []
            try:
                self._audit({
                    "event": "enrollment_activated",
                    "result": "active",
                    "user_id": USER["id"],
                    "template_id": template_id,
                    "samples": SAMPLES_REQUIRED,
                    "consent_version": CONSENT_VERSION,
                    "model_version": MODEL_VERSION,
                    "pipeline_version": PIPELINE_VERSION,
                }, failure_message="The audit log could not be written. The new enrollment was rolled back.")
            except ApiError:
                self._template = previous_template
                self._pending = previous_pending
                try:
                    self.store.delete_template()
                except StoreError:
                    logger.exception("Could not roll back the saved template after an audit failure.")
                raise

            return {
                "accepted": True,
                "enrolled": True,
                "pending_samples": 0,
                "samples_required": SAMPLES_REQUIRED,
                "message": "Voice enrolled. The template is active.",
            }

    def remove_enrollment(self) -> dict:
        with self._lock:
            try:
                self.store.delete_template()
            except StoreError as exc:
                logger.error("Template removal failed: %s", exc)
                raise ApiError(503, "unavailable", "The saved voice template could not be removed. No action was taken.") from exc
            self._template = None
            self._pending.clear()
            self._audit(
                {"event": "enrollment_removed", "result": "removed", "user_id": USER["id"]},
                failure_message="The enrollment was removed, but the audit log could not be written. Reload the page to check.",
            )
            return {
                "enrolled": False,
                "pending_samples": 0,
                "samples_required": SAMPLES_REQUIRED,
                "message": "Voice enrollment removed from this computer.",
            }

    @staticmethod
    def _responder_greeting(display_name: str) -> str:
        """The only place this POC builds a greeting. Called only after a match."""

        return f"Welcome back, {display_name}."

    def verify(self, wav_bytes: bytes, *, claimed_user: str, live_confirmed: bool) -> dict:
        session_id = "vs_" + secrets.token_hex(8)
        with self._lock:
            template = self._template
            claimed = (claimed_user or "").strip()
            live = check_placeholder_liveness(live_confirmed)
            base = {
                "event": "verification",
                "session_id": session_id,
                "claimed_user_id": claimed if claimed == USER["id"] else "unknown",
                "liveness_mode": live.mode,
                "liveness_passed": live.passed,
                "model_version": MODEL_VERSION,
                "pipeline_version": PIPELINE_VERSION,
                "policy_version": POLICY_VERSION,
                "threshold": self.match_threshold,
            }

            if template is None or claimed != USER["id"]:
                reason = "no_active_template" if claimed == USER["id"] else "unknown_or_unclaimed_user"
                self._audit({**base, "result": "not_enrolled", "reason": reason})
                return {
                    "session_id": session_id,
                    "result": "not_enrolled",
                    "verified": False,
                    "reply_text": None,
                    "message": "Voice sign-in is not set up for this account.",
                    "retry_allowed": False,
                }

            if not live.passed:
                self._audit({**base, "result": "not_verified", "reason": "liveness_not_confirmed"})
                return {
                    "session_id": session_id,
                    "result": "not_verified",
                    "verified": False,
                    "reply_text": None,
                    "message": "I could not verify this voice. Try again or use another method.",
                    "retry_allowed": False,
                }

            try:
                samples = decode_wav(wav_bytes)
            except InvalidAudio as exc:
                raise ApiError(400, "invalid_audio", str(exc)) from exc

            quality = assess_quality(samples)
            if not quality.passed:
                self._audit({**base, "result": "retry", "reason": quality.reason, "quality": quality.metrics()})
                return {
                    "session_id": session_id,
                    "result": "retry",
                    "verified": False,
                    "reply_text": None,
                    "message": QUALITY_MESSAGES.get(quality.reason or "", "The recording was not clear enough. Try again."),
                    "retry_allowed": True,
                }

            try:
                query = extract_embedding(samples)
            except FeatureError:
                self._audit({**base, "result": "retry", "reason": "not_enough_speech", "quality": quality.metrics()})
                return {
                    "session_id": session_id,
                    "result": "retry",
                    "verified": False,
                    "reply_text": None,
                    "message": QUALITY_MESSAGES["not_enough_speech"],
                    "retry_allowed": True,
                }

            if template["model_version"] != MODEL_VERSION or template["pipeline_version"] != PIPELINE_VERSION:
                self._audit({**base, "result": "not_enrolled", "reason": "template_version_mismatch",
                             "quality": quality.metrics()})
                return {
                    "session_id": session_id,
                    "result": "not_enrolled",
                    "verified": False,
                    "reply_text": None,
                    "message": "Voice sign-in needs to be set up again. Enroll your voice again.",
                    "retry_allowed": False,
                }

            enrollments = [np.asarray(vector, dtype=np.float64) for vector in template["embeddings"]]
            try:
                score_distance = template_distance(query, enrollments)
            except (ValueError, TypeError) as exc:
                logger.error("Template scoring failed: %s", exc)
                raise ApiError(503, "unavailable", "The saved voice template could not be scored. No action was taken.") from exc

            common = {**base, "quality": quality.metrics(), "distance": round(score_distance, 6),
                      "threshold": self.match_threshold}

            if not math.isfinite(score_distance) or score_distance > self.match_threshold:
                self._audit({**common, "result": "not_verified", "reason": "distance_above_threshold",
                             "user_id": USER["id"]})
                return {
                    "session_id": session_id,
                    "result": "not_verified",
                    "verified": False,
                    "reply_text": None,
                    "message": "I could not verify this voice. Try again or use another method.",
                    "retry_allowed": True,
                }

            # Every gate passed. Audit first: if that write fails, _audit raises and
            # no greeting is returned.
            greeting = self._responder_greeting(str(template.get("display_name") or USER["name"]))
            self._audit({
                **common,
                "result": "verified",
                "reason": "all_gates_passed",
                "user_id": USER["id"],
                "action": "greet",
            })
            return {
                "session_id": session_id,
                "result": "verified",
                "verified": True,
                "reply_text": greeting,
                "retry_allowed": False,
            }


class PocHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], app: VoicePocApp):
        super().__init__(address, PocHandler)
        self.app = app


class PocHandler(BaseHTTPRequestHandler):
    server: PocHTTPServer
    protocol_version = "HTTP/1.1"
    server_version = "VoiceGatePOC/1.0"
    sys_version = ""

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib method name
        logger.info("http %s %s", self.address_string(), fmt % args)

    def _common_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Permissions-Policy", "microphone=(self)")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._common_headers()
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, name: str) -> None:
        path = STATIC_DIR / name
        try:
            body = path.read_bytes()
        except OSError as exc:
            raise ApiError(404, "not_found", "The requested page was not found.") from exc
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES[name])
        self.send_header("Content-Length", str(len(body)))
        self._common_headers()
        self.end_headers()
        self.wfile.write(body)

    def _drain_request_body(self) -> None:
        """Read a small unread request body so an error reply can close cleanly."""
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return
        try:
            remaining = int(raw_length)
        except ValueError:
            self.close_connection = True
            return
        if remaining <= 0:
            return
        if remaining > 8_000_000:
            self.close_connection = True
            return
        while remaining > 0:
            chunk = self.rfile.read(min(65536, remaining))
            if not chunk:
                self.close_connection = True
                return
            remaining -= len(chunk)

    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self.close_connection = True
            raise ApiError(411, "length_required", "The request must include a Content-Length header.")
        try:
            length = int(raw_length)
        except ValueError as exc:
            self.close_connection = True
            raise ApiError(400, "invalid_length", "The Content-Length header is not valid.") from exc
        if length <= 0:
            self.close_connection = True
            raise ApiError(400, "empty_body", "Send a WAV recording in the request body.")
        if length > MAX_BODY_BYTES:
            self._drain_request_body()
            self.close_connection = True
            raise ApiError(413, "too_large", "The recording is too large. Keep it at 12 seconds or less.")
        body = self.rfile.read(length)
        if len(body) != length:
            self.close_connection = True
            raise ApiError(400, "incomplete_body", "The recording was not received in full.")
        return body

    def _require_wav(self) -> None:
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type not in WAV_CONTENT_TYPES:
            self._drain_request_body()
            raise ApiError(415, "unsupported_media_type", "Send the recording as audio/wav.")

    @staticmethod
    def _header_is_yes(value: str | None) -> bool:
        return (value or "").strip().lower() == "yes"

    def _handle_api_error(self, exc: ApiError) -> None:
        self.close_connection = True
        self._send_json(exc.status, exc.payload())

    def _guard(self, action) -> None:
        try:
            action()
        except ApiError as exc:
            self._handle_api_error(exc)
        except StoreError as exc:
            logger.error("Storage error: %s", exc)
            self.close_connection = True
            self._send_json(503, {"error": "unavailable", "message": "Local storage is unavailable. No action was taken."})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:  # pragma: no cover - last-resort safety net
            logger.exception("Unhandled request error")
            try:
                self.close_connection = True
                self._send_json(500, {"error": "server_error", "message": "The request failed. No action was taken."})
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self) -> None:  # noqa: N802 - stdlib method name
        def action() -> None:
            path = urlparse(self.path).path
            if path in STATIC_FILES:
                self._send_static(STATIC_FILES[path])
                return
            if path == "/api/status":
                self._send_json(200, self.server.app.status())
                return
            raise ApiError(404, "not_found", "The requested page was not found.")

        self._guard(action)

    def do_POST(self) -> None:  # noqa: N802 - stdlib method name
        def action() -> None:
            path = urlparse(self.path).path
            if path == "/api/enrollment/samples":
                self._require_wav()
                body = self._read_body()
                result = self.server.app.enroll_sample(
                    body,
                    consent=self._header_is_yes(self.headers.get("X-Voice-Consent")),
                    live_confirmed=self._header_is_yes(self.headers.get("X-Live-Confirm")),
                )
                self._send_json(200, result)
                return
            if path == "/api/verify":
                self._require_wav()
                body = self._read_body()
                claimed = (self.headers.get("X-Claimed-User") or "").strip()
                if not claimed or len(claimed) > 80:
                    raise ApiError(400, "missing_claim", "The X-Claimed-User header is required.")
                result = self.server.app.verify(
                    body,
                    claimed_user=claimed,
                    live_confirmed=self._header_is_yes(self.headers.get("X-Live-Confirm")),
                )
                self._send_json(200, result)
                return
            self._drain_request_body()
            raise ApiError(404, "not_found", "The requested endpoint was not found.")

        self._guard(action)

    def do_DELETE(self) -> None:  # noqa: N802 - stdlib method name
        def action() -> None:
            path = urlparse(self.path).path
            if path == "/api/enrollment":
                self._send_json(200, self.server.app.remove_enrollment())
                return
            raise ApiError(404, "not_found", "The requested endpoint was not found.")

        self._guard(action)


def _threshold_from_env() -> float:
    raw = os.environ.get("VOICE_MATCH_THRESHOLD", str(DEFAULT_MATCH_THRESHOLD))
    try:
        value = float(raw)
    except ValueError as exc:
        raise SystemExit("VOICE_MATCH_THRESHOLD must be a number, for example 0.40") from exc
    if not math.isfinite(value) or not 0.05 <= value <= 1.5:
        raise SystemExit("VOICE_MATCH_THRESHOLD must be between 0.05 and 1.5")
    return value


def _port_from_env() -> int:
    raw = os.environ.get("VOICE_POC_PORT", str(DEFAULT_PORT))
    try:
        value = int(raw)
    except ValueError as exc:
        raise SystemExit("VOICE_POC_PORT must be a whole number.") from exc
    if not 1 <= value <= 65535:
        raise SystemExit("VOICE_POC_PORT must be between 1 and 65535.")
    return value


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data_dir = Path(os.environ.get("VOICE_POC_DATA_DIR", str(ROOT / "data")))
    port = _port_from_env()
    try:
        app = VoicePocApp(data_dir, match_threshold=_threshold_from_env())
    except (StoreError, ValueError) as exc:
        logger.error("Cannot start: %s", exc)
        raise SystemExit(1) from exc

    try:
        server = PocHTTPServer(("127.0.0.1", port), app)
    except OSError as exc:
        logger.error("Cannot listen on 127.0.0.1:%d: %s", port, exc)
        raise SystemExit(1) from exc

    logger.info("VoiceGate POC is running at http://127.0.0.1:%d", port)
    logger.info("Data folder: %s", app.store.data_dir)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Stopping the server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
