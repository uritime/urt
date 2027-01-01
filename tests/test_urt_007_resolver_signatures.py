import hashlib
import http.server
import io
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.parse
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from uritime_urt import (
    ContentResolver,
    Registry,
    URTError,
    expand,
    normalize,
    parse_uri,
    sign_urt_descriptor,
    to_uri,
    validate_trust_policy,
    verify_signed_envelope,
)
from uritime_urt.autodo import DeliveryLedger
from uritime_urt.canonical import canonical_bytes, digest, reference_uri
from uritime_urt.cli import main as cli_main
from uritime_urt.materializer import Materializer
from uritime_urt.resolver import ed25519_public_from_seed, ed25519_sign, ed25519_verify

_TEST_SEED_A = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
_TEST_PUB_A = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
_TEST_SIG_EMPTY = (
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
)
_TEST_SEED_B = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"


class _ForbiddenSocket:
    def __call__(self, *args, **kwargs):
        raise AssertionError("Parser/normalizer must never open sockets without explicit resolver")


def _sample_doc():
    return normalize({"urt": "1", "kind": "instant", "at": "2026-09-01T12:00:00Z"})


class _TestHandler(http.server.BaseHTTPRequestHandler):
    routes = {}
    foreign_url = ""

    def log_message(self, format, *args):
        return

    def do_GET(self):
        route = self.routes.get(self.path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            return
        # A timed-out client releases the handler without a write to a closed socket.
        if "release" in route and route["release"].wait(timeout=2.0):
            return
        if "delay" in route:
            time.sleep(route["delay"])
        status = route.get("status", 200)
        self.send_response(status)
        for k, v in route.get("headers", {}).items():
            self.send_header(k, v)
        body = route.get("body", b"")
        if "Content-Type" not in route.get("headers", {}) and body:
            self.send_header("Content-Type", "application/json")
        self.end_headers()
        if body:
            self.wfile.write(body)


class URT007ResolverSignaturesTests(unittest.TestCase):
    def test_ac01_rfc8032_vector_and_zero_socket_offline_parser(self):
        self.assertEqual(ed25519_public_from_seed(_TEST_SEED_A), _TEST_PUB_A)
        self.assertEqual(ed25519_sign(_TEST_SEED_A, b""), _TEST_SIG_EMPTY)
        self.assertTrue(ed25519_verify(_TEST_PUB_A, b"", _TEST_SIG_EMPTY))

        bad_sig = _TEST_SIG_EMPTY[:-2] + f"{int(_TEST_SIG_EMPTY[-2:], 16) ^ 1:02x}"
        self.assertFalse(ed25519_verify(_TEST_PUB_A, b"", bad_sig))

        # Malleable S >= L rejection
        s_plus_l = int.from_bytes(bytes.fromhex(_TEST_SIG_EMPTY[64:]), "little") + (
            2**252 + 27742317777372353535851937790883648493
        )
        malleable = _TEST_SIG_EMPTY[:64] + s_plus_l.to_bytes(32, "little").hex()
        self.assertFalse(ed25519_verify(_TEST_PUB_A, b"", malleable))

        with tempfile.TemporaryDirectory() as tmp:
            reg = Registry(Path(tmp) / "reg.sqlite3")
            doc = _sample_doc()
            ref = reg.put(doc)
            inline = to_uri(doc, inline=True)
            orig_socket = socket.socket
            socket.socket = _ForbiddenSocket()
            try:
                self.assertEqual(parse_uri(inline), doc)
                self.assertEqual(parse_uri(ref, registry=reg), doc)
                self.assertEqual(len(expand(doc, after=datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc), before=datetime(2026, 9, 2, 0, 0, tzinfo=timezone.utc))), 1)
            finally:
                socket.socket = orig_socket

    def test_ac03_ac04_signed_envelope_tamper_context_revocation_and_rotation(self):
        doc = _sample_doc()
        pub_a = ed25519_public_from_seed(_TEST_SEED_A)
        pub_b = ed25519_public_from_seed(_TEST_SEED_B)
        policy_v1 = {
            "schema": "urt.trust-policy/v1",
            "version": 1,
            "allowed_contexts": ["urt.descriptor-attestation/v1"],
            "keys": [
                {
                    "key_id": "issuer-key-1",
                    "issuer": "urn:issuer:uritime-ops",
                    "algorithm": "ed25519-rfc8032",
                    "public_hex": pub_a,
                    "status": "active",
                    "not_before": "2026-01-01T00:00:00Z",
                    "not_after": "2027-01-01T00:00:00Z",
                }
            ],
        }
        env = sign_urt_descriptor(
            doc,
            issuer="urn:issuer:uritime-ops",
            key_id="issuer-key-1",
            seed_hex=_TEST_SEED_A,
            issued_at="2026-09-01T10:00:00Z",
        )
        res = verify_signed_envelope(
            env,
            trust_policy=policy_v1,
            now=datetime(2026, 9, 1, 11, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(res["content_integrity_verified"])
        self.assertTrue(res["issuer_verified"])
        self.assertFalse(res["execution_authorized"])

        # Tampered payload but valid SHA-256 reference? -> rejected
        tampered_doc = {**env, "document": {"urt": "1", "kind": "instant", "at": "2026-09-02T12:00:00Z"}}
        with self.assertRaises(URTError) as exc:
            verify_signed_envelope(tampered_doc, trust_policy=policy_v1)
        self.assertEqual(exc.exception.code, "reference_mismatch")

        # Tampered context confusion -> rejected even with valid SHA-256!
        wrong_ctx_env = sign_urt_descriptor(
            doc,
            issuer="urn:issuer:uritime-ops",
            key_id="issuer-key-1",
            seed_hex=_TEST_SEED_A,
            issued_at="2026-09-01T10:00:00Z",
            context="urt.other-context/v1",
        )
        with self.assertRaises(URTError) as exc:
            verify_signed_envelope(wrong_ctx_env, trust_policy=policy_v1, expected_context="urt.descriptor-attestation/v1")
        self.assertEqual(exc.exception.code, "signature_context_mismatch")

        # Issuer spoofing -> rejected
        with self.assertRaises(URTError) as exc:
            verify_signed_envelope({**env, "issuer": "urn:issuer:spoofed"}, trust_policy=policy_v1)
        self.assertEqual(exc.exception.code, "untrusted_issuer")

        # Unknown key -> rejected
        with self.assertRaises(URTError) as exc:
            verify_signed_envelope({**env, "key_id": "missing-key"}, trust_policy=policy_v1)
        self.assertEqual(exc.exception.code, "unknown_signing_key")

        # Expired key -> rejected
        with self.assertRaises(URTError) as exc:
            verify_signed_envelope(env, trust_policy=policy_v1, now=datetime(2027, 2, 1, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(exc.exception.code, "expired_signing_key")

        # Key rotation + revocation in trust policy v2
        policy_v2 = {
            "schema": "urt.trust-policy/v1",
            "version": 2,
            "allowed_contexts": ["urt.descriptor-attestation/v1"],
            "keys": [
                {**policy_v1["keys"][0], "status": "revoked"},
                {
                    "key_id": "issuer-key-2",
                    "issuer": "urn:issuer:uritime-ops",
                    "algorithm": "ed25519-rfc8032",
                    "public_hex": pub_b,
                    "status": "active",
                },
            ],
        }
        with self.assertRaises(URTError) as exc:
            verify_signed_envelope(env, trust_policy=policy_v2)
        self.assertEqual(exc.exception.code, "revoked_signing_key")

        env_v2 = sign_urt_descriptor(
            doc,
            issuer="urn:issuer:uritime-ops",
            key_id="issuer-key-2",
            seed_hex=_TEST_SEED_B,
            issued_at="2026-09-01T11:00:00Z",
        )
        res2 = verify_signed_envelope(env_v2, trust_policy=policy_v2)
        self.assertEqual(res2["policy_version"], 2)
        self.assertTrue(res2["issuer_verified"])

    def test_ac02_ac05_ac06_controlled_local_http_server_and_no_execution(self):
        doc = _sample_doc()
        ref = reference_uri(doc)
        wrong_doc = normalize({"urt": "1", "kind": "instant", "at": "2026-10-01T12:00:00Z"})
        pub_a = ed25519_public_from_seed(_TEST_SEED_A)
        policy = {
            "schema": "urt.trust-policy/v1",
            "version": 1,
            "allowed_contexts": ["urt.descriptor-attestation/v1"],
            "keys": [
                {
                    "key_id": "issuer-key-1",
                    "issuer": "urn:issuer:uritime-ops",
                    "algorithm": "ed25519-rfc8032",
                    "public_hex": pub_a,
                    "status": "active",
                }
            ],
        }
        env = sign_urt_descriptor(
            doc,
            issuer="urn:issuer:uritime-ops",
            key_id="issuer-key-1",
            seed_hex=_TEST_SEED_A,
            issued_at="2026-09-01T10:00:00Z",
        )
        tampered_env = {**env, "signature_hex": "00" * 64}

        release_slow = threading.Event()
        routes = {
            "/valid-env.json": {"body": json.dumps(env).encode("utf-8")},
            # A normal response can outlast the deliberately short timeout below.
            "/tampered-sig.json": {"delay": 0.25, "body": json.dumps(tampered_env).encode("utf-8")},
            "/wrong-hash.json": {"body": canonical_bytes(wrong_doc)},
            "/redirect-same": {"status": 302, "headers": {"Location": "/valid-env.json"}},
            "/redirect-loop": {"status": 302, "headers": {"Location": "/redirect-loop"}},
            "/redirect-foreign": {"status": 302, "headers": {"Location": "http://127.0.0.1:9/evil.json"}},
            "/oversized.json": {"body": b"{" + b"a" * 512 + b"}"},
            "/html.html": {"headers": {"Content-Type": "text/html"}, "body": b"<html></html>"},
            "/slow.json": {"release": release_slow, "body": json.dumps(env).encode("utf-8")},
        }

        class Handler(_TestHandler):
            pass

        Handler.routes = routes
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        origin = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                reg = Registry(tmp_path / "reg.sqlite3")
                cache = tmp_path / "cache.json"
                options = dict(allowed_origins=[origin], max_bytes=4096, max_redirects=2, cache_path=cache)
                resolver = ContentResolver(timeout_seconds=5.0, **options)

                # AC-06: resolving and verifying must NEVER touch DeliveryLedger/Materializer
                with patch.object(DeliveryLedger, "materialize", side_effect=AssertionError("no execution")), patch.object(
                    Materializer, "tick", side_effect=AssertionError("no materializer")
                ):
                    report = resolver.resolve(
                        f"{origin}/redirect-same",
                        expected_reference=ref,
                        registry=reg,
                        trust_policy=policy,
                    )
                self.assertEqual(report["reference"], ref)
                self.assertTrue(report["content_integrity_verified"])
                self.assertTrue(report["issuer_verified"])
                self.assertFalse(report["execution_authorized"])
                self.assertEqual(report["redirect_hops"], 1)
                self.assertEqual(reg.get(ref), doc)

                # Foreign origin rejected
                with self.assertRaises(URTError) as exc:
                    resolver.resolve("http://127.0.0.1:9/valid-env.json", expected_reference=ref)
                self.assertEqual(exc.exception.code, "origin_not_allowed")

                # Redirect outside allowed_origins rejected
                with self.assertRaises(URTError) as exc:
                    resolver.resolve(f"{origin}/redirect-foreign", expected_reference=ref, trust_policy=policy)
                self.assertEqual(exc.exception.code, "redirect_origin_rejected")

                # Exceeded redirect hop limit rejected
                with self.assertRaises(URTError) as exc:
                    resolver.resolve(f"{origin}/redirect-loop", expected_reference=ref, trust_policy=policy)
                self.assertEqual(exc.exception.code, "redirect_limit_exceeded")

                # Wrong digest must be refused BEFORE registry insert
                reg2 = Registry(tmp_path / "reg2.sqlite3")
                with self.assertRaises(URTError) as exc:
                    resolver.resolve(f"{origin}/wrong-hash.json", expected_reference=ref, registry=reg2)
                self.assertEqual(exc.exception.code, "reference_mismatch")
                with self.assertRaises(URTError):
                    reg2.get(ref)

                # Corrupted signature refused
                with self.assertRaises(URTError) as exc:
                    resolver.resolve(f"{origin}/tampered-sig.json", expected_reference=ref, trust_policy=policy)
                self.assertEqual(exc.exception.code, "signature_invalid")

                # Media-type refused
                with self.assertRaises(URTError) as exc:
                    resolver.resolve(f"{origin}/html.html", expected_reference=ref)
                self.assertEqual(exc.exception.code, "unsupported_media_type")

                # Only this request is meant to time out.
                short = ContentResolver(timeout_seconds=0.15, **options)
                try:
                    with self.assertRaises(URTError) as exc:
                        short.resolve(f"{origin}/slow.json", expected_reference=ref, trust_policy=policy)
                    self.assertEqual(exc.exception.code, "resolver_timeout")
                finally:
                    release_slow.set()

                # Oversized response enforced
                small_resolver = ContentResolver(allowed_origins=[origin], max_bytes=256)
                with self.assertRaises(URTError) as exc:
                    small_resolver.resolve(f"{origin}/oversized.json", expected_reference=ref)
                self.assertEqual(exc.exception.code, "response_too_large")

                # Tampered cache conflict detected
                cache_data = json.loads(cache.read_text(encoding="utf-8"))
                cache_data["entries"][ref]["document_sha256"] = "0" * 64
                cache.write_text(json.dumps(cache_data), encoding="utf-8")
                with self.assertRaises(URTError) as exc:
                    resolver.resolve(f"{origin}/valid-env.json", expected_reference=ref, trust_policy=policy)
                self.assertEqual(exc.exception.code, "resolver_cache_conflict")

                # CLI smoke for `urt resolver verify` & `urt resolver resolve`
                env_file = tmp_path / "env.json"
                pol_file = tmp_path / "pol.json"
                env_file.write_text(json.dumps(env), encoding="utf-8")
                pol_file.write_text(json.dumps(policy), encoding="utf-8")
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli_main(["resolver", "verify", "--envelope", str(env_file), "--trust-policy", str(pol_file)])
                self.assertEqual(rc, 0)
                self.assertFalse(json.loads(buf.getvalue())["execution_authorized"])

                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc = cli_main([
                        "resolver",
                        "resolve",
                        "--url",
                        f"{origin}/valid-env.json",
                        "--expected-reference",
                        ref,
                        "--allowed-origin",
                        origin,
                        "--trust-policy",
                        str(pol_file),
                    ])
                self.assertEqual(rc, 0)
                cli_res = json.loads(buf2.getvalue())
                self.assertTrue(cli_res["issuer_verified"])
                self.assertFalse(cli_res["execution_authorized"])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
