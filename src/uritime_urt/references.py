"""An experimental URI grammar. Parsing has no network or execution side effect."""
from __future__ import annotations

import base64
import re

from .canonical import canonical_bytes, read_json, reference_uri
from .errors import URTError
from .model import normalize

MAX_URI_LENGTH = 90_000
_HASH = re.compile(r"urt:v1:sha256:[0-9a-f]{64}\Z")


def to_uri(document: dict, *, inline: bool = False) -> str:
    doc = normalize(document)
    if not inline:
        return reference_uri(doc)
    if doc["kind"] == "instant":
        return "urt:v1:instant:" + doc["at"]
    if doc["kind"] == "interval":
        return "urt:v1:interval:" + doc["start"] + "/" + doc["end"]
    payload = base64.urlsafe_b64encode(canonical_bytes(doc)).decode("ascii").rstrip("=")
    return "urt:v1:json:" + payload


def parse_uri(value: str, *, registry=None) -> dict:
    if not isinstance(value, str) or len(value) > MAX_URI_LENGTH or not value.isascii():
        raise URTError("invalid_uri", "Expected bounded ASCII URT URI")
    if value[:4].lower() != "urt:":
        raise URTError("unsupported_scheme", "Only experimental urt: values are resolved; no network dereference")
    value = "urt:" + value[4:]
    if any(x in value for x in ("?", "#", "%", "[", "]", "\\", " ")):
        raise URTError("invalid_uri", "Query, fragment and percent-encoded forms are not part of the URT v1 inline grammar")
    if _HASH.fullmatch(value):
        if registry is None:
            raise URTError("unresolved_reference", "A hash reference needs an explicit local registry")
        doc = normalize(registry.get(value))
        if reference_uri(doc) != value:
            raise URTError("reference_mismatch", "Registry body does not match reference digest")
        return doc
    if value.startswith("urt:v1:instant:"):
        return normalize({"urt": "1", "kind": "instant", "at": value[len("urt:v1:instant:"):]})
    if value.startswith("urt:v1:interval:"):
        pair = value[len("urt:v1:interval:"):].split("/")
        if len(pair) != 2:
            raise URTError("invalid_uri", "Interval needs exactly start/end")
        return normalize({"urt": "1", "kind": "interval", "start": pair[0], "end": pair[1]})
    if value.startswith("urt:v1:json:"):
        encoded = value[len("urt:v1:json:"):]
        if not encoded or not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
            raise URTError("invalid_uri", "Expected unpadded base64url")
        try:
            raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        except ValueError as exc:
            raise URTError("invalid_uri", "Invalid base64url") from exc
        if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != encoded:
            raise URTError("invalid_uri", "Noncanonical base64 pad bits")
        return normalize(read_json(raw))
    raise URTError("invalid_uri", "Unknown URT version, form or digest")

