"""Opt-in origin-bounded HTTP resolver and RFC 8032 signed-envelope trust layer (`URT-007`).

`parse_uri`, `to_uri`, and `normalize` remain 100% network-free. Resolving or
verifying a descriptor never creates Autodo goals, starts workers, or grants
execution authority (`execution_authorized` is always False).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from .canonical import canonical_bytes, digest, read_json, reference_uri
from .errors import URTError
from .model import normalize
from .registry import Registry
from .timeutil import ensure_utc, format_instant, parse_instant

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)
_K = (2 * _D) % _P


def _recover_x(y: int, x_bit: int) -> int:
    if y >= _P:
        raise URTError("signature_invalid", "Curve y-coordinate out of field range")
    u = (y * y - 1) % _P
    v = (_D * y * y + 1) % _P
    v3 = pow(v, 3, _P)
    v7 = pow(v, 7, _P)
    x = (u * v3 * pow(u * v7, (_P - 5) // 8, _P)) % _P
    check = (v * x * x) % _P
    if check == (-u) % _P:
        x = (x * _I) % _P
    elif check != u:
        raise URTError("signature_invalid", "Point is not on Ed25519 curve")
    if x == 0 and x_bit == 1:
        raise URTError("signature_invalid", "Invalid canonical zero x-parity")
    if (x & 1) != x_bit:
        x = _P - x
    return x


_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX = _recover_x(_BY, 0)
_BASE_POINT = (_BX, _BY, 1, (_BX * _BY) % _P)
_IDENTITY = (0, 1, 1, 0)


def _pt_add(p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (t1 * _K * t2) % _P
    d = (2 * z1 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return ((e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P)


def _scalar_mult(pt: tuple[int, int, int, int], scalar: int) -> tuple[int, int, int, int]:
    acc = _IDENTITY
    cur = pt
    k = scalar
    while k > 0:
        if k & 1:
            acc = _pt_add(acc, cur)
        cur = _pt_add(cur, cur)
        k >>= 1
    return acc


def _encode_point(pt: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = pt
    inv_z = pow(z, _P - 2, _P)
    xr = (x * inv_z) % _P
    yr = (y * inv_z) % _P
    return (yr | ((xr & 1) << 255)).to_bytes(32, "little")


def _decode_point(raw: bytes) -> tuple[int, int, int, int]:
    if len(raw) != 32:
        raise URTError("signature_invalid", "Expected 32-byte Ed25519 point")
    val = int.from_bytes(raw, "little")
    x_bit = val >> 255
    y = val & ((1 << 255) - 1)
    x = _recover_x(y, x_bit)
    return (x, y, 1, (x * y) % _P)


def _point_equal(p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]) -> bool:
    x1, y1, z1, _ = p1
    x2, y2, z2, _ = p2
    return (x1 * z2 - x2 * z1) % _P == 0 and (y1 * z2 - y2 * z1) % _P == 0


def _decode_hex_bytes(value: Any, *, length: int, code: str, label: str) -> bytes:
    if not isinstance(value, str) or len(value) != length * 2 or not re.fullmatch(r"[0-9a-f]+\Z", value):
        raise URTError(code, f"{label} must be {length * 2} lowercase hex characters")
    return bytes.fromhex(value)


def _expand_seed(seed: bytes) -> tuple[int, bytes, bytes]:
    digest_bytes = hashlib.sha512(seed).digest()
    a = int.from_bytes(digest_bytes[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    prefix = digest_bytes[32:]
    pub = _encode_point(_scalar_mult(_BASE_POINT, a))
    return a, prefix, pub


def ed25519_public_from_seed(seed_hex: str) -> str:
    """Derive RFC 8032 Ed25519 32-byte public key hex from a 32-byte lowercase hex seed."""
    seed = _decode_hex_bytes(seed_hex, length=32, code="invalid_signing_seed", label="seed_hex")
    _, _, pub = _expand_seed(seed)
    return pub.hex()


def ed25519_sign(seed_hex: str, message: bytes) -> str:
    """Sign raw bytes using deterministic RFC 8032 Ed25519."""
    if not isinstance(message, (bytes, bytearray)):
        raise URTError("signature_invalid", "Signed payload must be bytes")
    seed = _decode_hex_bytes(seed_hex, length=32, code="invalid_signing_seed", label="seed_hex")
    a, prefix, pub = _expand_seed(seed)
    r = int.from_bytes(hashlib.sha512(prefix + bytes(message)).digest(), "little") % _L
    r_bytes = _encode_point(_scalar_mult(_BASE_POINT, r))
    k = int.from_bytes(hashlib.sha512(r_bytes + pub + bytes(message)).digest(), "little") % _L
    s = (r + k * a) % _L
    return (r_bytes + s.to_bytes(32, "little")).hex()


def ed25519_verify(public_hex: str, message: bytes, signature_hex: str) -> bool:
    """Verify an RFC 8032 Ed25519 signature cleanly without non-canonical S malleability."""
    if not isinstance(message, (bytes, bytearray)):
        raise URTError("signature_invalid", "Verified payload must be bytes")
    pub_bytes = _decode_hex_bytes(public_hex, length=32, code="signature_invalid", label="public_hex")
    sig_bytes = _decode_hex_bytes(signature_hex, length=64, code="signature_invalid", label="signature_hex")
    s_int = int.from_bytes(sig_bytes[32:], "little")
    if s_int >= _L:
        return False
    try:
        a_pt = _decode_point(pub_bytes)
        r_pt = _decode_point(sig_bytes[:32])
    except URTError:
        return False
    k = int.from_bytes(hashlib.sha512(sig_bytes[:32] + pub_bytes + bytes(message)).digest(), "little") % _L
    lhs = _scalar_mult(_BASE_POINT, (8 * s_int) % _L)
    rhs = _pt_add(_scalar_mult(r_pt, 8), _scalar_mult(a_pt, (8 * k) % _L))
    return _point_equal(lhs, rhs)


_TRUST_POLICY_SCHEMA = "urt.trust-policy/v1"
_ENVELOPE_SCHEMA = "urt.signed-envelope/v1"
_CACHE_SCHEMA = "urt.resolver-cache/v1"
_RESOLVE_REPORT_SCHEMA = "urt.resolve-report/v1"
_SIG_DOMAIN = "URT-SIGNATURE-V1"
_DEFAULT_CONTEXT = "urt.descriptor-attestation/v1"
_HEX64_RE = re.compile(r"urt:v1:sha256:[0-9a-f]{64}\Z")
_SAFE_ID_RE = re.compile(r"[A-Za-z0-9_.:/@-]{1,128}\Z")


def _bound_str(value: Any, *, code: str, label: str, max_len: int = 200) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= max_len or value != value.strip() or not _SAFE_ID_RE.fullmatch(value):
        raise URTError(code, f"{label} must match bounded ASCII identifier grammar")
    return value


def validate_trust_policy(policy: Any) -> dict[str, Any]:
    """Validate a closed versioned trust policy (`urt.trust-policy/v1`) without remote key fetches."""
    allowed_top = {"schema", "version", "allowed_contexts", "keys"}
    if not isinstance(policy, dict) or set(policy) != allowed_top or policy.get("schema") != _TRUST_POLICY_SCHEMA:
        raise URTError("invalid_trust_policy", "Expected closed urt.trust-policy/v1 object")
    ver = policy["version"]
    if type(ver) is not int or ver < 1 or ver >= 2**53:
        raise URTError("invalid_trust_policy", "Trust policy version must be a safe positive integer")
    contexts = policy["allowed_contexts"]
    if not isinstance(contexts, list) or not 1 <= len(contexts) <= 32:
        raise URTError("invalid_trust_policy", "allowed_contexts must be a nonempty bounded list")
    clean_contexts = [_bound_str(c, code="invalid_trust_policy", label="allowed_contexts[]") for c in contexts]

    raw_keys = policy["keys"]
    if not isinstance(raw_keys, list) or len(raw_keys) > 256:
        raise URTError("invalid_trust_policy", "keys must be a bounded list")

    allowed_key_fields = {"key_id", "issuer", "algorithm", "public_hex", "status", "not_before", "not_after"}
    seen_kids: set[str] = set()
    clean_keys: list[dict[str, Any]] = []
    for entry in raw_keys:
        if not isinstance(entry, dict) or not {"key_id", "issuer", "algorithm", "public_hex", "status"} <= set(entry) or set(entry) - allowed_key_fields:
            raise URTError("invalid_trust_policy", "Invalid trust policy key entry fields")
        kid = _bound_str(entry["key_id"], code="invalid_trust_policy", label="key_id")
        if kid in seen_kids:
            raise URTError("invalid_trust_policy", f"Duplicate key_id in trust policy: {kid}")
        seen_kids.add(kid)
        issuer = _bound_str(entry["issuer"], code="invalid_trust_policy", label="issuer")
        if entry["algorithm"] != "ed25519-rfc8032":
            raise URTError("unsupported_signature_algorithm", f"Unsupported signing algorithm {entry['algorithm']!r}")
        pub_bytes = _decode_hex_bytes(entry["public_hex"], length=32, code="invalid_trust_policy", label="public_hex")
        _decode_point(pub_bytes)
        status = entry["status"]
        if status not in {"active", "revoked"}:
            raise URTError("invalid_trust_policy", f"Key status must be 'active' or 'revoked', got {status!r}")
        cleaned: dict[str, Any] = {
            "key_id": kid,
            "issuer": issuer,
            "algorithm": "ed25519-rfc8032",
            "public_hex": entry["public_hex"],
            "status": status,
        }
        nb_dt = None
        na_dt = None
        if entry.get("not_before") is not None:
            nb_dt = ensure_utc(parse_instant(entry["not_before"]))
            cleaned["not_before"] = format_instant(nb_dt)
        if entry.get("not_after") is not None:
            na_dt = ensure_utc(parse_instant(entry["not_after"]))
            cleaned["not_after"] = format_instant(na_dt)
        if nb_dt and na_dt and na_dt <= nb_dt:
            raise URTError("invalid_trust_policy", f"Key {kid} has not_after <= not_before")
        clean_keys.append(cleaned)

    return {
        "schema": _TRUST_POLICY_SCHEMA,
        "version": ver,
        "allowed_contexts": clean_contexts,
        "keys": clean_keys,
    }


def _signing_payload_bytes(
    *,
    context: str,
    reference: str,
    issuer: str,
    key_id: str,
    issued_at: str,
) -> bytes:
    return canonical_bytes({
        "domain": _SIG_DOMAIN,
        "context": context,
        "profile": "urt-v1",
        "reference": reference,
        "issuer": issuer,
        "key_id": key_id,
        "issued_at": issued_at,
    })


def sign_urt_descriptor(
    document: dict[str, Any],
    *,
    issuer: str,
    key_id: str,
    seed_hex: str,
    issued_at: datetime | str,
    context: str = _DEFAULT_CONTEXT,
) -> dict[str, Any]:
    """Create a domain-separated `urt.signed-envelope/v1` binding canonical reference, profile, issuer, and context."""
    doc = normalize(document)
    ref = reference_uri(doc)
    clean_issuer = _bound_str(issuer, code="invalid_envelope", label="issuer")
    clean_kid = _bound_str(key_id, code="invalid_envelope", label="key_id")
    clean_ctx = _bound_str(context, code="invalid_envelope", label="context")
    issued_iso = format_instant(ensure_utc(issued_at if isinstance(issued_at, datetime) else parse_instant(issued_at)))
    sig_bytes = _signing_payload_bytes(
        context=clean_ctx,
        reference=ref,
        issuer=clean_issuer,
        key_id=clean_kid,
        issued_at=issued_iso,
    )
    signature_hex = ed25519_sign(seed_hex, sig_bytes)
    return {
        "schema": _ENVELOPE_SCHEMA,
        "profile": "urt-v1",
        "context": clean_ctx,
        "reference": ref,
        "document": doc,
        "issuer": clean_issuer,
        "key_id": clean_kid,
        "issued_at": issued_iso,
        "algorithm": "ed25519-rfc8032",
        "signature_hex": signature_hex,
    }


def verify_signed_envelope(
    envelope: Any,
    *,
    trust_policy: dict[str, Any],
    expected_context: str = _DEFAULT_CONTEXT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify content integrity AND issuer attestation without granting execution authority."""
    policy = validate_trust_policy(trust_policy)
    required = {"schema", "profile", "context", "reference", "document", "issuer", "key_id", "issued_at", "algorithm", "signature_hex"}
    if not isinstance(envelope, dict) or set(envelope) != required or envelope.get("schema") != _ENVELOPE_SCHEMA:
        raise URTError("invalid_envelope", "Expected closed urt.signed-envelope/v1 object")
    if envelope["profile"] != "urt-v1":
        raise URTError("signature_context_mismatch", f"Unsupported envelope profile {envelope['profile']!r}")
    if envelope["algorithm"] != "ed25519-rfc8032":
        raise URTError("unsupported_signature_algorithm", f"Unsupported signature algorithm {envelope['algorithm']!r}")

    doc = normalize(envelope["document"])
    actual_ref = reference_uri(doc)
    if envelope["reference"] != actual_ref:
        raise URTError("reference_mismatch", "Envelope reference digest does not match normalized document")

    env_ctx = envelope["context"]
    if env_ctx != expected_context or env_ctx not in policy["allowed_contexts"]:
        raise URTError("signature_context_mismatch", f"Envelope context {env_ctx!r} does not match expected policy context {expected_context!r}")

    issued_iso = format_instant(parse_instant(envelope["issued_at"]))
    if issued_iso != envelope["issued_at"]:
        raise URTError("invalid_envelope", "Envelope issued_at must be canonical UTC format")

    key_entry = next((k for k in policy["keys"] if k["key_id"] == envelope["key_id"]), None)
    if key_entry is None:
        raise URTError("unknown_signing_key", f"Signing key_id {envelope['key_id']!r} not present in trust policy")
    if key_entry["issuer"] != envelope["issuer"]:
        raise URTError("untrusted_issuer", f"Key {envelope['key_id']!r} is bound to {key_entry['issuer']!r}, not {envelope['issuer']!r}")
    if key_entry["status"] == "revoked":
        raise URTError("revoked_signing_key", f"Signing key_id {envelope['key_id']!r} is revoked in trust policy v{policy['version']}")

    check_now = ensure_utc(now) if now is not None else None
    if check_now is not None:
        if "not_before" in key_entry and check_now < parse_instant(key_entry["not_before"]):
            raise URTError("expired_signing_key", f"Signing key_id {envelope['key_id']!r} is not yet valid")
        if "not_after" in key_entry and check_now >= parse_instant(key_entry["not_after"]):
            raise URTError("expired_signing_key", f"Signing key_id {envelope['key_id']!r} has expired")

    msg = _signing_payload_bytes(
        context=env_ctx,
        reference=actual_ref,
        issuer=envelope["issuer"],
        key_id=envelope["key_id"],
        issued_at=envelope["issued_at"],
    )
    if not ed25519_verify(key_entry["public_hex"], msg, envelope["signature_hex"]):
        raise URTError("signature_invalid", "Ed25519 signature verification failed")

    return {
        "schema": "urt.envelope-verification/v1",
        "content_integrity_verified": True,
        "issuer_verified": True,
        "execution_authorized": False,
        "reference": actual_ref,
        "issuer": envelope["issuer"],
        "key_id": envelope["key_id"],
        "context": env_ctx,
        "policy_version": policy["version"],
        "document": doc,
    }


def _normalize_origin(raw_url: str, *, error_code: str = "invalid_resolver_config") -> str:
    if not isinstance(raw_url, str) or not raw_url or "*" in raw_url or any(ch.isspace() for ch in raw_url):
        raise URTError(error_code, f"Origin URL must be explicit without wildcards or whitespace: {raw_url!r}")
    parsed = urllib.parse.urlsplit(raw_url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise URTError(error_code, f"Only explicit http/https origins without credentials are allowed: {raw_url!r}")
    port = parsed.port
    if port is None:
        port = 80 if scheme == "http" else 443
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{scheme}://{host}:{port}"


class ContentResolver:
    """Explicitly enabled, bounded HTTP/HTTPS resolver separated cleanly from `parse_uri` and execution."""

    def __init__(
        self,
        *,
        allowed_origins: list[str] | tuple[str, ...],
        max_bytes: int = 65_536,
        timeout_seconds: float = 5.0,
        max_redirects: int = 2,
        allowed_media_types: tuple[str, ...] | frozenset[str] = ("application/json", "application/urt+json"),
        cache_path: str | Path | None = None,
    ):
        if not isinstance(allowed_origins, (list, tuple)) or not 1 <= len(allowed_origins) <= 64:
            raise URTError("invalid_resolver_config", "allowed_origins must be a nonempty bounded list")
        self.allowed_origins = frozenset(_normalize_origin(o) for o in allowed_origins)
        if type(max_bytes) is not int or not 128 <= max_bytes <= 1_048_576:
            raise URTError("invalid_resolver_config", "max_bytes must be integer in 128..1048576")
        self.max_bytes = max_bytes
        if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool) or not 0.05 <= float(timeout_seconds) <= 60.0:
            raise URTError("invalid_resolver_config", "timeout_seconds must be in 0.05..60.0")
        self.timeout_seconds = float(timeout_seconds)
        if type(max_redirects) is not int or not 0 <= max_redirects <= 5:
            raise URTError("invalid_resolver_config", "max_redirects must be integer in 0..5")
        self.max_redirects = max_redirects
        self.allowed_media_types = frozenset(str(mt).split(";", 1)[0].strip().lower() for mt in allowed_media_types)
        if not self.allowed_media_types:
            raise URTError("invalid_resolver_config", "allowed_media_types must be nonempty")
        if cache_path is not None:
            cp = Path(cache_path).expanduser()
            if cp.is_symlink() or cp.parent.is_symlink():
                raise URTError("resolver_cache_path", "Symlink cache path is forbidden")
            self.cache_path: Path | None = cp.resolve()
        else:
            self.cache_path = None

    def _assert_origin_allowed(self, url: str, *, code: str) -> str:
        origin = _normalize_origin(url, error_code=code)
        if origin not in self.allowed_origins:
            raise URTError(code, f"Origin {origin} is outside allowed_origins")
        return origin

    def _load_cache(self) -> dict[str, Any]:
        if self.cache_path is None or not self.cache_path.exists():
            return {"schema": _CACHE_SCHEMA, "version": 1, "entries": {}}
        try:
            data = read_json(self.cache_path.read_bytes())
        except URTError as exc:
            raise URTError("resolver_cache_conflict", f"Invalid local resolver cache JSON: {exc.message}") from exc
        if (
            not isinstance(data, dict)
            or data.get("schema") != _CACHE_SCHEMA
            or data.get("version") != 1
            or not isinstance(data.get("entries"), dict)
        ):
            raise URTError("resolver_cache_conflict", "Unrecognized or incompatible resolver cache format")
        return data

    def _record_cache(self, *, reference: str, origin: str, doc: dict[str, Any], issuer_info: dict[str, Any] | None) -> None:
        if self.cache_path is None:
            return
        cache = self._load_cache()
        entries = cache["entries"]
        doc_sha = digest(doc)
        if reference in entries:
            existing = entries[reference]
            if not isinstance(existing, dict) or existing.get("document_sha256") != doc_sha:
                raise URTError("resolver_cache_conflict", f"Cached entry for {reference} conflicts with resolved content digest")
            return
        entries[reference] = {
            "reference": reference,
            "origin": origin,
            "document_sha256": doc_sha,
            "document": doc,
            "issuer": issuer_info["issuer"] if issuer_info else None,
            "policy_version": issuer_info["policy_version"] if issuer_info else None,
        }
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.parent / f".{self.cache_path.name}.tmp-{os.getpid()}"
        tmp.write_bytes(canonical_bytes(cache))
        os.replace(tmp, self.cache_path)

    def resolve(
        self,
        url: str,
        *,
        expected_reference: str,
        registry: Registry | None = None,
        trust_policy: dict[str, Any] | None = None,
        expected_context: str = _DEFAULT_CONTEXT,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Explicitly fetch, validate size/media-type/redirect/digest/signature before optional cache/registry write.

        Never triggers goal creation, materialization, or execution (`execution_authorized` is always False).
        """
        if not isinstance(expected_reference, str) or not _HEX64_RE.fullmatch(expected_reference):
            raise URTError("invalid_uri", "expected_reference must match urt:v1:sha256:<64-hex>")

        initial_origin = self._assert_origin_allowed(url, code="origin_not_allowed")
        hops: list[str] = [url]
        resolver = self

        class _BoundedRedirectHandler(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                joined = urllib.parse.urljoin(req.full_url, newurl)
                resolver._assert_origin_allowed(joined, code="redirect_origin_rejected")
                hops.append(joined)
                if len(hops) - 1 > resolver.max_redirects:
                    raise URTError("redirect_limit_exceeded", f"Exceeded max_redirects={resolver.max_redirects}")
                return super().redirect_request(req, fp, code, msg, headers, joined)

        opener = urllib.request.build_opener(_BoundedRedirectHandler())
        req = urllib.request.Request(url, headers={"Accept": ", ".join(sorted(self.allowed_media_types))}, method="GET")
        try:
            with opener.open(req, timeout=self.timeout_seconds) as resp:
                ctype_raw = resp.headers.get("Content-Type", "")
                ctype = ctype_raw.split(";", 1)[0].strip().lower()
                if ctype not in self.allowed_media_types:
                    raise URTError("unsupported_media_type", f"Content-Type {ctype!r} is outside allowed_media_types")
                cl_raw = resp.headers.get("Content-Length")
                if cl_raw is not None:
                    try:
                        if int(cl_raw) > self.max_bytes:
                            raise URTError("response_too_large", f"Content-Length {cl_raw} exceeds max_bytes={self.max_bytes}")
                    except ValueError:
                        pass
                body = resp.read(self.max_bytes + 1)
                if len(body) > self.max_bytes:
                    raise URTError("response_too_large", f"Response body exceeds max_bytes={self.max_bytes}")
        except URTError:
            raise
        except (socket.timeout, TimeoutError) as exc:
            raise URTError("resolver_timeout", f"HTTP resolution timed out after {self.timeout_seconds}s") from exc
        except urllib.error.HTTPError as exc:
            raise URTError("resolver_http_error", f"HTTP status {exc.code} from {url}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise URTError("resolver_timeout", f"HTTP resolution timed out after {self.timeout_seconds}s") from exc
            raise URTError("resolver_network_error", f"HTTP resolution failed: {exc.reason}") from exc
        except http.client.HTTPException as exc:
            raise URTError("resolver_network_error", f"HTTP protocol error: {exc}") from exc

        payload = read_json(body)
        if not isinstance(payload, dict):
            raise URTError("invalid_descriptor", "Resolved payload must be a JSON object")

        verification = None
        if payload.get("schema") == _ENVELOPE_SCHEMA:
            if trust_policy is not None:
                verification = verify_signed_envelope(
                    payload,
                    trust_policy=trust_policy,
                    expected_context=expected_context,
                    now=now,
                )
                doc = verification["document"]
            else:
                doc = normalize(payload.get("document"))
                if payload.get("reference") != reference_uri(doc):
                    raise URTError("reference_mismatch", "Signed envelope reference mismatch")
        else:
            if trust_policy is not None:
                raise URTError("missing_signed_envelope", "Trusted verification requested but resolved payload is unsigned")
            doc = normalize(payload)

        actual_ref = reference_uri(doc)
        if actual_ref != expected_reference:
            raise URTError(
                "reference_mismatch",
                f"Resolved canonical reference {actual_ref} does not match expected {expected_reference}",
            )

        # Check cache conflict before touching Registry, then record verified entries.
        self._record_cache(reference=actual_ref, origin=initial_origin, doc=doc, issuer_info=verification)
        if registry is not None:
            registry.put(doc)

        return {
            "schema": _RESOLVE_REPORT_SCHEMA,
            "reference": actual_ref,
            "content_integrity_verified": True,
            "issuer_verified": verification is not None,
            "execution_authorized": False,
            "origin": initial_origin,
            "redirect_hops": len(hops) - 1,
            "bytes_read": len(body),
            "verification": verification,
            "document": doc,
        }


__all__ = [
    "ContentResolver",
    "ed25519_public_from_seed",
    "ed25519_sign",
    "ed25519_verify",
    "sign_urt_descriptor",
    "validate_trust_policy",
    "verify_signed_envelope",
]
