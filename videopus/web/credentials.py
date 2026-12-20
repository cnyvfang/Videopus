"""Local encrypted API keys. HTTP clients receive opaque references only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading

from cryptography.fernet import Fernet, InvalidToken


KEY_FIELDS = ("api_key", "main_agent_api_key", "sub_agent_api_key")
REFERENCE = re.compile(r"[a-f0-9]{64}")


def validate_references(value) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - set(KEY_FIELDS):
        raise ValueError("Invalid saved API key references.")
    if any(not isinstance(ref, str) or not REFERENCE.fullmatch(ref) for ref in value.values()):
        raise ValueError("Invalid saved API key reference.")
    return dict(value)


def key_scope(settings: dict, field: str) -> dict:
    endpoint_field = field.removesuffix("api_key") + "api_base_url"
    return {"provider": settings.get("api_client_type"),
            "endpoint": settings.get(endpoint_field) or settings.get("api_base_url") or ""}


class CredentialStore:
    def __init__(self, data_dir: Path):
        self.directory = data_dir / ".credentials"
        self.lock = threading.Lock()

    def _cipher(self) -> Fernet:
        if self.directory.is_symlink():
            raise ValueError("The credential directory must not be a symbolic link.")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.directory.chmod(0o700)
        path = self.directory / "master.key"
        if not path.exists():
            if any(self.directory.glob("*.enc")) or any(
                any((self.directory.parent / bucket).glob("*/configuration.enc")) for bucket in ("runs", "trash")
            ):
                raise ValueError("The local encryption key is missing. Restore master.key before using saved API keys.")
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(Fernet.generate_key())
                    output.flush()
                    os.fsync(output.fileno())
        if path.is_symlink():
            raise ValueError("The encryption key must not be a symbolic link.")
        path.chmod(0o600)
        try:
            return Fernet(path.read_bytes())
        except ValueError:
            raise ValueError("The local encryption key is invalid. Restore master.key to use saved API keys.") from None

    def _read(self, cipher: Fernet, reference: str, field: str, settings: dict) -> str:
        path = self.directory / f"{reference}.enc"
        if path.is_symlink() or not path.is_file():
            raise ValueError("A saved API key is unavailable on this server. Re-enter it in API Settings.")
        try:
            record = json.loads(cipher.decrypt(path.read_bytes()))
        except (InvalidToken, ValueError):
            raise ValueError("A saved API key could not be decrypted. Re-enter it in API Settings.") from None
        if record.get("field") != field or record.get("scope") != key_scope(settings, field):
            raise ValueError("The connection for a saved API key changed. Re-enter that key or remove it in API Settings.")
        return record["value"]

    def _write(self, cipher: Fernet, field: str, value: str, settings: dict) -> str:
        reference = secrets.token_hex(32)
        encrypted = cipher.encrypt(json.dumps({"field": field, "scope": key_scope(settings, field), "value": value}).encode())
        descriptor, temporary = tempfile.mkstemp(dir=self.directory, prefix=".pending-")
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(encrypted)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.directory / f"{reference}.enc")
        finally:
            Path(temporary).unlink(missing_ok=True)
        return reference

    def save(self, profiles) -> dict:
        if not isinstance(profiles, list) or len(profiles) > 100:
            raise ValueError("Invalid credential profiles.")
        result = {}
        created = []
        with self.lock:
            try:
                cipher = None
                for profile in profiles:
                    if not isinstance(profile, dict) or not isinstance(profile.get("id"), str):
                        raise ValueError("Invalid credential profile.")
                    profile_id = profile["id"]
                    if not profile_id or len(profile_id) > 128 or profile_id in result:
                        raise ValueError("Invalid or duplicate credential profile ID.")
                    settings = profile.get("settings")
                    if not isinstance(settings, dict):
                        raise ValueError("Invalid credential settings.")
                    references = validate_references(profile.get("credentials"))
                    saved = {}
                    for field in KEY_FIELDS:
                        value = settings.get(field)
                        if value is not None and (not isinstance(value, str) or len(value) > 16384):
                            raise ValueError("API keys must be strings of at most 16,384 characters.")
                        if value:
                            cipher = cipher or self._cipher()
                            saved[field] = self._write(cipher, field, value, settings)
                            created.append(saved[field])
                        elif field in references:
                            cipher = cipher or self._cipher()
                            self._read(cipher, references[field], field, settings)
                            saved[field] = references[field]
                    result[profile_id] = saved
            except Exception:
                for reference in created:
                    (self.directory / f"{reference}.enc").unlink(missing_ok=True)
                raise
        return result

    def resolve(self, settings: dict, references) -> dict:
        references = validate_references(references)
        resolved = dict(settings)
        if not references:
            return resolved
        with self.lock:
            cipher = self._cipher()
            for field, reference in references.items():
                if settings.get(field):
                    raise ValueError("Supply either a saved API key reference or a new key, not both.")
                resolved[field] = self._read(cipher, reference, field, settings)
        return resolved

    def save_run_configuration(self, folder: Path, configuration: dict):
        """Keep an immutable, encrypted snapshot with the run's cleanup lifecycle."""
        with self.lock:
            encrypted = self._cipher().encrypt(json.dumps(configuration).encode())
            descriptor, temporary = tempfile.mkstemp(dir=folder, prefix=".configuration-")
            try:
                with os.fdopen(descriptor, "wb") as output:
                    output.write(encrypted)
                    output.flush()
                    os.fsync(output.fileno())
                os.replace(temporary, folder / "configuration.enc")
            finally:
                Path(temporary).unlink(missing_ok=True)

    def load_run_configuration(self, folder: Path) -> dict | None:
        path = folder / "configuration.enc"
        if folder.is_symlink() or path.is_symlink():
            raise ValueError("The conversation configuration must not be a symbolic link.")
        if not path.exists():
            # Older runs predate configuration snapshots.
            return None
        with self.lock:
            try:
                return json.loads(self._cipher().decrypt(path.read_bytes()))
            except InvalidToken:
                raise ValueError("The conversation configuration could not be decrypted. Restore the local encryption key or start a new task.") from None

    def delete(self, references):
        if not isinstance(references, list) or len(references) > 1000 or any(
            not isinstance(ref, str) or not REFERENCE.fullmatch(ref) for ref in references
        ):
            raise ValueError("Invalid saved API key references.")
        with self.lock:
            if self.directory.is_symlink():
                raise ValueError("The credential directory must not be a symbolic link.")
            for reference in references:
                (self.directory / f"{reference}.enc").unlink(missing_ok=True)
