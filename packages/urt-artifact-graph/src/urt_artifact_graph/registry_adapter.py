"""Read a pinned Registry export. The caller owns the runtime and trust anchor."""

from __future__ import annotations

import re
from email.parser import BytesParser
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from .demo import strict_load
from .profiles import GATE, load_profiles
from .replay import digest, instant

PACKAGE = "urt-artifact-graph"
OWNER = "uritime/urt"
LOGICAL = "urn:uritime:urt:package:urt-artifact-graph"
CATALOG = "wellmanifest.registry/projection/v1"
DISCOVERY = "registry.cross-runtime-discovery/v1"
BINDING = "registry.pinned-organism-binding/v1"
PROFILE_FILES = ("project-profiles.json", "project-profiles.lock.json", "public.json")
SPEC = "graph.registry.policy"
INDEX = "projection.json"
META = INDEX + ".meta.json"
MAX_BYTES = 8 * 1024 * 1024
PIN_FIELDS = {"schema", "owner", "revision", "version", "organization_id", "binding_id",
              "observed_at", "valid_until", "files"}


def _require(ok):
    if not ok:
        raise ValueError("unverified identity")


def _bytes(path, limit=MAX_BYTES):
    _require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    _require(0 < len(raw) <= limit)
    return raw


def _snapshot(root, pin, expected):
    _require(root.is_absolute() and root.resolve(strict=True) == root and root.is_dir())
    _require(sha256(pin).hexdigest() == expected)
    obj = strict_load(pin)
    _require(set(obj) == PIN_FIELDS and obj["schema"] == "urt-artifact-graph.registry-pin/v1")
    _require(obj["owner"] == OWNER and re.fullmatch(r"[a-f0-9]{40}", obj["revision"]))
    _require(re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", obj["version"]))
    _require(re.fullmatch(r"org_[A-Za-z0-9._:-]{1,156}", obj["organization_id"]))
    _require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}", obj["binding_id"]))
    wheel = "urt_artifact_graph-" + obj["version"] + "-py3-none-any.whl"
    files = obj["files"]
    _require(isinstance(files, dict) and set(files) == {wheel, *PROFILE_FILES, SPEC, INDEX, META, "binding.json"})
    data = {}
    for name in files:
        raw = _bytes(root / name)
        _require(sha256(raw).hexdigest() == files[name])
        data[name] = raw
    return obj, wheel, data


def _catalog(root, obj, wheel, data, load_projection):
    # Reject indirect reads before calling the installed runtime. This contract
    # accepts one flat, static, source-tracked export and no generated extras.
    doc, meta = strict_load(data[INDEX]), strict_load(data[META])
    _require(doc["schema"] == CATALOG and doc["source_dsl"] == SPEC and doc["ttl"] is None)
    _require(doc["authority"] == "catalog_only_no_execution_grant"
             and doc["grants_execution_authority"] is False)
    _require(meta["schema"] == "wellmanifest.registry/sidecar/v1" and meta["source"] == SPEC)
    _require(meta["target"] == INDEX and meta["targetFormat"] == "repo-json@1")
    _require(not meta.get("extraArtifacts") and meta["projectionId"] == doc["projection_id"])
    names = {wheel, *PROFILE_FILES}
    expected = [{"path": name, "sha256": "sha256:" + obj["files"][name]} for name in sorted(names)]
    _require(meta["sourceDigests"] == expected)
    catalog = load_projection(root / INDEX, root=root, spec_path=root / SPEC,
                              expected_target_schema=CATALOG, check_sources=True, check_ttl=True)
    _require(catalog.authority == "catalog_only_no_execution_grant"
             and catalog.grants_execution_authority is False)
    _require(catalog.artifact_sha256 == "sha256:" + obj["files"][INDEX]
             and catalog.spec_sha256 == "sha256:" + obj["files"][SPEC]
             and catalog.semantic_sha256 == meta["semanticSha256"])
    _require(catalog.projection_id == doc["projection_id"] and catalog.target_schema == CATALOG)
    _require(len(catalog.entries) == catalog.entry_count == len(names))
    _require(list(catalog.entries) == doc["entries"])
    for entry in catalog.entries:
        name = entry["id"]
        _require(name in names)
        names.remove(name)
        _require(entry["source_path"] == name and entry["uri"] == "artifact://" + name)
        _require(entry["repository"] == OWNER and entry["revision"] == obj["revision"])
        _require(entry["effects"] == ["read"] and entry["sensitivity"] == "public"
                 and entry["source_kind"] == "artifact")
        _require(entry["content_sha256"] == "sha256:" + obj["files"][name])
    return catalog


def _package(obj, wheel, data):
    # Validate metadata and data members without importing or extracting the wheel.
    with ZipFile(BytesIO(data[wheel])) as archive:
        members = archive.infolist()
        _require(len(members) == len(set(archive.namelist())) <= 256)
        _require(sum(item.file_size for item in members) <= MAX_BYTES)
        _require(archive.testzip() is None)
        metadata, = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        msg = BytesParser().parsebytes(archive.read(metadata), headersonly=True)
        _require(msg.get_all("Name") == [PACKAGE] and msg.get_all("Version") == [obj["version"]])
        for name in PROFILE_FILES:
            _require(archive.read("urt_artifact_graph/" + name) == data[name])
    _, lock = load_profiles()
    here = Path(__file__).parent
    _require(all(_bytes(here / name) == data[name] for name in PROFILE_FILES))
    return {
        "logical_urn": LOGICAL, "version": obj["version"], "repository": OWNER,
        "revision": obj["revision"], "wheel_sha256": obj["files"][wheel],
        "profiles": sorted(lock["profiles"], key=lambda item: item["state_urn"]),
    }


def _discovery_only(value):
    _require(value["discovery_only"] is True)
    for name in ("execution_authorized", "deployment_authorized", "peer_authorized"):
        _require(value[name] is False)
    for name in ("merge_authorized", "authorization", "acceptance_granted", "execution_allowed",
                 "executionAuthorized", "deploymentAuthorized", "peerAuthorized", "mergeAuthorized"):
        _require(value.get(name, False) is False)


def _discover(discover, obj, binding, identity):
    # Only the shared, immutable part of the Python and JS replies is portable.
    expected = dict(organization_id=obj["organization_id"], binding_id=obj["binding_id"],
                    owner=OWNER, revision=obj["revision"], contract_version=obj["version"],
                    digest="sha256:" + digest(identity))
    _require(set(binding) == {*expected, "schema", "layers", "allowed_runners", "transport", "payload"})
    _require(binding["schema"] == BINDING and binding["payload"] == identity)
    _require(set(binding["layers"]) == {"standard_ref", "schema_ref", "process_uri", "instance_id"})
    _require(all(binding[k] == v for k, v in expected.items()))
    _require(binding["transport"] == "stdio-local")
    query = dict(organizationId=expected["organization_id"], bindingId=expected["binding_id"],
                 expectedRepository=OWNER, expectedRevision=expected["revision"],
                 expectedDigest=expected["digest"], expectedContractVersion=expected["contract_version"],
                 selectedTransport="stdio-local")
    result = discover([binding], query)
    _require(result["schema"] == DISCOVERY and type(result["count"]) is int and result["count"] == 1)
    _require(result.get("organization_id", expected["organization_id"]) == expected["organization_id"])
    _discovery_only(result)
    row, = result["bindings"]
    _discovery_only(row)
    _require(row["qualified"] is True and row["schema"] == BINDING)
    _require(all(row[k] == v for k, v in expected.items()))
    return expected


def read_identity(directory, *, pin_sha256, as_of, load_projection, discover):
    """Use installed, caller-selected readers. No imports, URLs or options from the export."""
    result = dict(GATE, status="UNKNOWN", registration="UNKNOWN", schema="urt-artifact-graph.identity/v1")
    phase = "pin"
    try:
        root = Path(directory)
        _require(re.fullmatch(r"[a-f0-9]{64}", pin_sha256))
        _require(root.is_absolute() and root.resolve(strict=True) == root)
        pin = _bytes(root / "identity.json", 16384)
        obj, wheel, data = _snapshot(root, pin, pin_sha256)
        phase = "freshness"
        _require(instant(obj["observed_at"]) <= instant(as_of) < instant(obj["valid_until"]))
        phase = "catalog"
        catalog = _catalog(root, obj, wheel, data, load_projection)
        phase = "package"
        identity = _package(obj, wheel, data)
        phase = "discovery"
        binding = _discover(discover, obj, strict_load(data["binding.json"]), identity)
        phase = "changed-during-read"
        _require(_bytes(root / "identity.json", 16384) == pin)
        _require(all(_bytes(root / name) == value for name, value in data.items()))
    except Exception:
        # External readers can raise provider-specific errors with private context.
        return dict(result, reason=phase)
    return dict(result, status="METADATA_VERIFIED", identity=identity, binding=binding,
                pin_sha256=pin_sha256, as_of=as_of, observed_at=obj["observed_at"],
                valid_until=obj["valid_until"], spec=catalog.spec_sha256,
                artifact=catalog.artifact_sha256, semantic=catalog.semantic_sha256)
