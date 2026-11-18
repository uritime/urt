"""RFC 8785 JSON Canonicalization Scheme and domain-separated URT identities."""
from __future__ import annotations

import hashlib
import json
from typing import Any

import rfc8785

from .errors import URTError

MAX_JSON_BYTES = 1_048_576


def canonical_bytes(value: Any) -> bytes:
    try:
        return rfc8785.dumps(value)
    except (rfc8785.CanonicalizationError, TypeError, ValueError, RecursionError) as exc:
        raise URTError("invalid_canonical_json", str(exc)) from exc


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def reference_uri(normalized_document: dict) -> str:
    """Caller supplies a validated normal form; hashing never resolves references."""
    return "urt:v1:sha256:" + digest(normalized_document)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise URTError("duplicate_json_key", key)
        result[key] = value
    return result


def read_json(data: str | bytes) -> Any:
    if isinstance(data, bytes):
        if len(data) > MAX_JSON_BYTES:
            raise URTError("input_limit", "JSON exceeds 1 MiB")
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise URTError("invalid_json", "Expected UTF-8") from exc
    try:
        if not isinstance(data, str) or len(data.encode("utf-8")) > MAX_JSON_BYTES:
            raise URTError("input_limit", "JSON exceeds 1 MiB or is not text")
    except UnicodeEncodeError as exc:
        raise URTError("invalid_json", "Invalid Unicode scalar value") from exc
    try:
        value = json.loads(data, object_pairs_hook=_unique_object,
                           parse_constant=lambda value: (_ for _ in ()).throw(URTError("invalid_json", value)))
        canonical_bytes(value)  # Reject nonfinite, surrogate and unsafe-integer inputs.
        return value
    except URTError:
        raise
    except (ValueError, RecursionError) as exc:
        raise URTError("invalid_json", str(exc)) from exc

