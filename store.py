"""Local encrypted template storage and append-only audit log for the POC."""

from __future__ import annotations

import json
import math
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


class StoreError(RuntimeError):
    """The local store or audit log could not be read or written safely."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class LocalStore:
    """Stores one encrypted template and a JSON Lines audit file in a local folder."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StoreError("The local data folder could not be created.") from exc
        self.key_path = self.data_dir / "secret.key"
        self.template_path = self.data_dir / "template.enc"
        self.audit_path = self.data_dir / "audit.jsonl"
        self._lock = threading.RLock()
        self._fernet = Fernet(self._load_or_create_key())

    def _load_or_create_key(self) -> bytes:
        if self.key_path.exists():
            try:
                key = self.key_path.read_bytes().strip()
                Fernet(key)
                return key
            except Exception as exc:
                raise StoreError("The local encryption key is not valid.") from exc

        key = Fernet.generate_key()
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            fd = os.open(self.key_path, flags, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(key + b"\n")
            return key
        except FileExistsError:
            # A second local process created the key first. Use that key.
            try:
                key = self.key_path.read_bytes().strip()
                Fernet(key)
                return key
            except Exception as exc:
                raise StoreError("The local encryption key is not valid.") from exc
        except OSError as exc:
            raise StoreError("The local encryption key could not be saved.") from exc

    def load_template(self) -> dict[str, Any] | None:
        """Return the active template, None when none exists, or raise on damage."""

        with self._lock:
            if not self.template_path.exists():
                return None
            try:
                token = self.template_path.read_bytes()
                data = json.loads(self._fernet.decrypt(token).decode("utf-8"))
                if not isinstance(data, dict) or data.get("state") != "ACTIVE":
                    raise ValueError("Template is not active.")
                embeddings = data.get("embeddings")
                if not isinstance(embeddings, list) or not embeddings:
                    raise ValueError("Template has no embeddings.")
                for vector in embeddings:
                    if not isinstance(vector, list) or not vector:
                        raise ValueError("Template embedding is invalid.")
                    if not all(isinstance(value, (int, float)) and math.isfinite(float(value)) for value in vector):
                        raise ValueError("Template embedding has an invalid value.")
                return data
            except StoreError:
                raise
            except (InvalidToken, ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
                raise StoreError("The saved voice template could not be read.") from exc

    def save_template(self, template: dict[str, Any]) -> None:
        payload = json.dumps(template, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        try:
            token = self._fernet.encrypt(payload)
        except Exception as exc:
            raise StoreError("The voice template could not be encrypted.") from exc
        with self._lock:
            self._atomic_write(self.template_path, token)

    def delete_template(self) -> bool:
        with self._lock:
            try:
                if self.template_path.exists():
                    self.template_path.unlink()
                    return True
                return False
            except OSError as exc:
                raise StoreError("The saved voice template could not be removed.") from exc

    def append_audit(self, event: dict[str, Any]) -> None:
        """Append one event and flush it to disk. Raise if it cannot be stored."""

        record = {"time": utc_now(), **event}
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=True) + "\n"
        with self._lock:
            try:
                with self.audit_path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(line)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:
                raise StoreError("The local audit log could not be written.") from exc

    def _atomic_write(self, path: Path, payload: bytes) -> None:
        temp_name: str | None = None
        try:
            fd, temp_name = tempfile.mkstemp(dir=self.data_dir, prefix=".template-", suffix=".tmp")
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            temp_name = None
        except OSError as exc:
            raise StoreError("The voice template could not be saved.") from exc
        finally:
            if temp_name:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
