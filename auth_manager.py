"""Device pairing, cryptographic verification, and token management for Laptop Remote.

Selected pairing protocol:
  Out-of-Band Authenticated Ephemeral ECDH (P-256) + HKDF-SHA256 + HMAC-SHA256
  key confirmation + AES-256-GCM token wrapping.

Security properties:
  - QR code delivers the host's ephemeral P-256 public key and pairing_id out of band.
  - A 6-digit cryptographically random one-time PIN is entered by the user.
  - Because the shared secret depends on both ephemeral ECDH private keys, an
    eavesdropper cannot perform offline PIN guessing against captured messages.
  - Each pairing session is single-use, short-lived (default 180s), and locks
    after MAX_PIN_ATTEMPTS (default 5) failed attempts.
  - Only SHA-256 hashes of device tokens are persisted on disk or sent to the
    signaling server.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

PAIRING_TTL_SECONDS = 180
MAX_PIN_ATTEMPTS = 5
TOKEN_TTL_DAYS = 90


def hash_token(token: str) -> str:
    """Return the lowercase SHA-256 hex digest of a token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def derive_room_id(host_pubkey_bytes: bytes) -> str:
    """Derive a deterministic 32-char self-certifying room_id from raw Ed25519 pubkey bytes."""
    return hashlib.sha256(host_pubkey_bytes).hexdigest()[:32]


def build_host_auth_message(challenge: str, room_id: str) -> bytes:
    """Canonical message signed by the host Ed25519 key for signaling authentication."""
    return json.dumps(
        ["laptop-remote-host-auth-v1", challenge, room_id],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def sign_host_challenge(
    private_key: ed25519.Ed25519PrivateKey,
    challenge: str,
    room_id: str,
) -> str:
    """Sign a signaling challenge and return base64-encoded 64-byte Ed25519 signature."""
    sig = private_key.sign(build_host_auth_message(challenge, room_id))
    return _b64_encode(sig)


def _b64_encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64_decode(data: str) -> bytes:
    return base64.b64decode(data.encode("ascii"), validate=True)


def _derive_pairing_keys(
    shared_secret: bytes,
    pairing_id: str,
    pin: str,
) -> tuple[bytes, bytes]:
    """Derive (k_auth, k_wrap) from ECDH shared secret and PIN using HKDF-SHA256."""
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=64,
        salt=pairing_id.encode("utf-8"),
        info=b"laptop-remote-pair-v1:" + pin.encode("utf-8"),
    ).derive(shared_secret)
    return derived[:32], derived[32:64]


def _build_transcript(
    pairing_id: str,
    room_id: str,
    host_pub_b64: str,
    client_pub_b64: str,
    device_id: str,
    device_name: str,
) -> bytes:
    """Canonical JSON array encoding to prevent delimiter-injection ambiguity."""
    return json.dumps(
        [pairing_id, room_id, host_pub_b64, client_pub_b64, device_id, device_name],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


@dataclass
class PairingSession:
    """In-memory ephemeral pairing session on the Windows host."""

    pairing_id: str
    room_id: str
    pin: str
    private_key: ec.EllipticCurvePrivateKey
    public_key_b64: str
    created_at: float
    expires_at: float
    attempts: int = 0
    used: bool = False
    locked: bool = False

    def is_active(self, now: float | None = None) -> bool:
        current = time.time() if now is None else now
        return (not self.used) and (not self.locked) and (current <= self.expires_at)

    def to_qr_payload(self, signaling_url: str) -> dict[str, Any]:
        return {
            "v": 1,
            "signaling_url": signaling_url,
            "room_id": self.room_id,
            "pairing_id": self.pairing_id,
            "host_pubkey": self.public_key_b64,
            "expires_at": int(self.expires_at),
        }


def default_store_path() -> Path:
    env_path = os.environ.get("LAPTOP_REMOTE_STORE_PATH", "").strip()
    if env_path:
        return Path(env_path)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home()
    return base / "LaptopRemote" / "paired_devices.json"


class DeviceStore:
    """Persistent store for paired Android devices and Ed25519 host identity."""

    def __init__(self, store_path: Path | str | None = None) -> None:
        self.path = Path(store_path) if store_path is not None else default_store_path()
        self._devices: dict[str, dict[str, Any]] = {}
        self._host_private_key_b64: str | None = None
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self._devices = {}
            self._host_private_key_b64 = None
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._devices = {}
            self._host_private_key_b64 = None
            return
        if isinstance(raw, dict):
            self._devices = raw.get("devices") if isinstance(raw.get("devices"), dict) else {}
            key_b64 = raw.get("host_private_key")
            self._host_private_key_b64 = key_b64 if isinstance(key_b64, str) and key_b64 else None
        else:
            self._devices = {}
            self._host_private_key_b64 = None

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {"version": 1, "devices": self._devices}
        if self._host_private_key_b64:
            payload["host_private_key"] = self._host_private_key_b64
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._restrict_file_permissions()

    def _restrict_file_permissions(self) -> None:
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        if os.name == "nt":
            username = os.environ.get("USERNAME", "").strip()
            if username:
                try:
                    subprocess.run(
                        [
                            "icacls",
                            str(self.path),
                            "/inheritance:r",
                            "/grant:r",
                            f"{username}:(R,W)",
                        ],
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass

    def get_or_create_host_identity(self) -> tuple[ed25519.Ed25519PrivateKey, bytes, str]:
        """Return (private_key, raw_pubkey_bytes, room_id), generating if missing/corrupted."""
        if self._host_private_key_b64:
            try:
                raw_priv = _b64_decode(self._host_private_key_b64)
                if len(raw_priv) == 32:
                    priv = ed25519.Ed25519PrivateKey.from_private_bytes(raw_priv)
                    pub_bytes = priv.public_key().public_bytes(
                        serialization.Encoding.Raw,
                        serialization.PublicFormat.Raw,
                    )
                    return priv, pub_bytes, derive_room_id(pub_bytes)
            except Exception:
                pass

        priv = ed25519.Ed25519PrivateKey.generate()
        raw_priv = priv.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        pub_bytes = priv.public_key().public_bytes(
            serialization.Encoding.Raw,
            serialization.PublicFormat.Raw,
        )
        self._host_private_key_b64 = _b64_encode(raw_priv)
        self.save()
        return priv, pub_bytes, derive_room_id(pub_bytes)

    def add_device(
        self,
        device_id: str,
        device_name: str,
        token: str,
        ttl_days: int = TOKEN_TTL_DAYS,
    ) -> dict[str, Any]:
        if device_id in self._devices:
            raise ValueError("Device ID already registered")
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=ttl_days)
        record = {
            "device_id": device_id,
            "device_name": device_name[:64] if device_name else "Android Device",
            "paired_at": now.isoformat(),
            "expires_at": expires.isoformat(),
            "token_hash": hash_token(token),
            "revoked": False,
        }
        self._devices[device_id] = record
        self.save()
        return {
            "device_id": record["device_id"],
            "device_name": record["device_name"],
            "paired_at": record["paired_at"],
            "expires_at": record["expires_at"],
        }

    def list_devices(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for rec in self._devices.values():
            result.append(
                {
                    "device_id": rec["device_id"],
                    "device_name": rec["device_name"],
                    "paired_at": rec["paired_at"],
                    "expires_at": rec["expires_at"],
                    "revoked": bool(rec.get("revoked", False)),
                }
            )
        return result

    def is_device_authorized(self, device_id: str) -> bool:
        """Return True iff device exists, is not revoked, and is not expired."""
        if not device_id:
            return False
        rec = self._devices.get(device_id)
        if not rec or rec.get("revoked", False):
            return False
        try:
            expires_at = datetime.fromisoformat(rec["expires_at"])
        except (KeyError, ValueError):
            return False
        return datetime.now(timezone.utc) < expires_at

    def verify_device_token(self, device_id: str, token: str) -> bool:
        if not token or not self.is_device_authorized(device_id):
            return False
        rec = self._devices[device_id]
        return hmac.compare_digest(hash_token(token), rec.get("token_hash", ""))

    def active_token_hashes(self) -> list[str]:
        now = datetime.now(timezone.utc)
        hashes_list: list[str] = []
        for rec in self._devices.values():
            if rec.get("revoked", False):
                continue
            try:
                if now >= datetime.fromisoformat(rec["expires_at"]):
                    continue
            except (KeyError, ValueError):
                continue
            token_hash = rec.get("token_hash")
            if isinstance(token_hash, str) and token_hash:
                hashes_list.append(token_hash)
        return hashes_list

    def revoke_device(self, device_id: str) -> bool:
        rec = self._devices.get(device_id)
        if not rec:
            return False
        rec["revoked"] = True
        self.save()
        return True

    def remove_device(self, device_id: str) -> bool:
        if device_id not in self._devices:
            return False
        del self._devices[device_id]
        self.save()
        return True

    def remove_all_devices(self) -> int:
        count = len(self._devices)
        self._devices.clear()
        self.save()
        return count


class PairingManager:
    """Creates pairing sessions and verifies client pairing proofs."""

    def __init__(self, store: DeviceStore, room_id: str) -> None:
        self.store = store
        self.room_id = room_id
        self.current_session: PairingSession | None = None

    def start_pairing(self, ttl_seconds: int = PAIRING_TTL_SECONDS) -> PairingSession:
        private_key = ec.generate_private_key(ec.SECP256R1())
        pub_bytes = private_key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        now = time.time()
        session = PairingSession(
            pairing_id=secrets.token_urlsafe(16),
            room_id=self.room_id,
            pin=f"{secrets.randbelow(1_000_000):06d}",
            private_key=private_key,
            public_key_b64=_b64_encode(pub_bytes),
            created_at=now,
            expires_at=now + ttl_seconds,
        )
        self.current_session = session
        return session

    def process_pair_request(
        self,
        request_payload: dict[str, Any],
        now: float | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Verify a client pairing request.

        Returns (response_payload, pairing_succeeded).
        """
        session = self.current_session
        if session is None:
            return {"type": "pair_error", "message": "Pairing mode is not active"}, False

        current_time = time.time() if now is None else now
        if session.used:
            return {"type": "pair_error", "message": "Pairing session already used"}, False
        if session.locked:
            return {"type": "pair_error", "message": "Pairing session locked due to failed attempts"}, False
        if current_time > session.expires_at:
            return {"type": "pair_error", "message": "Pairing session expired"}, False

        pairing_id = request_payload.get("pairing_id")
        if not isinstance(pairing_id, str) or not hmac.compare_digest(pairing_id, session.pairing_id):
            return {"type": "pair_error", "message": "Invalid pairing session"}, False

        client_pub_b64 = request_payload.get("client_pubkey")
        device_id = request_payload.get("device_id")
        device_name = request_payload.get("device_name", "Android Device")
        proof_b64 = request_payload.get("proof")

        if (
            not isinstance(client_pub_b64, str)
            or not isinstance(device_id, str)
            or not (4 <= len(device_id) <= 64)
            or not isinstance(device_name, str)
            or not isinstance(proof_b64, str)
        ):
            return {"type": "pair_error", "message": "Malformed pairing request"}, False

        try:
            client_pub_bytes = _b64_decode(client_pub_b64)
            client_pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), client_pub_bytes)
            client_proof = _b64_decode(proof_b64)
        except Exception:
            return {"type": "pair_error", "message": "Invalid cryptographic parameters"}, False

        shared_secret = session.private_key.exchange(ec.ECDH(), client_pub_key)
        k_auth, k_wrap = _derive_pairing_keys(shared_secret, session.pairing_id, session.pin)
        transcript = _build_transcript(
            session.pairing_id,
            session.room_id,
            session.public_key_b64,
            client_pub_b64,
            device_id,
            device_name,
        )
        expected_client_proof = hmac.new(k_auth, b"client:" + transcript, hashlib.sha256).digest()

        if not hmac.compare_digest(expected_client_proof, client_proof):
            session.attempts += 1
            if session.attempts >= MAX_PIN_ATTEMPTS:
                session.locked = True
                return {"type": "pair_error", "message": "Pairing locked due to failed attempts"}, False
            return {"type": "pair_error", "message": "Invalid PIN"}, False

        # Reject duplicate device_id before consuming the pairing session or issuing a token.
        if device_id in self.store._devices:
            return {"type": "pair_error", "message": "Device ID already registered"}, False

        # PIN verified: mark single-use session consumed before issuing credential.
        session.used = True
        token = secrets.token_urlsafe(32)
        record_meta = self.store.add_device(device_id=device_id, device_name=device_name, token=token)

        host_proof = hmac.new(k_auth, b"host:" + transcript, hashlib.sha256).digest()
        nonce = secrets.token_bytes(12)
        token_bundle = json.dumps(
            {
                "device_id": record_meta["device_id"],
                "device_token": token,
                "expires_at": record_meta["expires_at"],
            }
        ).encode("utf-8")
        encrypted_bundle = AESGCM(k_wrap).encrypt(nonce, token_bundle, session.pairing_id.encode("utf-8"))

        return (
            {
                "type": "pair_result",
                "room_id": session.room_id,
                "pairing_id": session.pairing_id,
                "host_proof": _b64_encode(host_proof),
                "nonce": _b64_encode(nonce),
                "encrypted_credential": _b64_encode(encrypted_bundle),
            },
            True,
        )
