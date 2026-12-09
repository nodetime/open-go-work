"""握手验签:签名载荷 = UTF-8 字符串 f"{nonce}.{node_id}.{ts}"(ts 毫秒),ed25519。"""
from __future__ import annotations

import base64
import binascii
import hmac

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from modules.open_workd.domain.node import InvalidPublicKey, NodeRecord, decode_public_key
from modules.open_workd.domain.protocol_gen import Auth

MS_PER_SECOND = 1000


class HandshakeRejected(Exception):
    """握手失败;reason 只进日志,不回给对端(避免泄露节点是否存在)。"""


def signing_payload(nonce: str, node_id: int, ts: int) -> bytes:
    return f"{nonce}.{node_id}.{ts}".encode()


def verify_auth(
    auth: Auth,
    *,
    node: NodeRecord | None,
    expected_nonce: str,
    now_ms: int,
    window_seconds: int,
) -> NodeRecord:
    if node is None:
        raise HandshakeRejected("node not found")
    if node.revoked_at is not None:
        raise HandshakeRejected("node revoked")
    if not hmac.compare_digest(auth.nonce.encode(), expected_nonce.encode()):
        raise HandshakeRejected("nonce mismatch")
    if abs(now_ms - auth.ts) > window_seconds * MS_PER_SECOND:
        raise HandshakeRejected("timestamp outside signature window")
    try:
        public_key = Ed25519PublicKey.from_public_bytes(decode_public_key(node.public_key))
        signature = base64.b64decode(auth.signature, validate=True)
        public_key.verify(signature, signing_payload(auth.nonce, auth.node_id, auth.ts))
    except (InvalidPublicKey, InvalidSignature, binascii.Error, ValueError) as exc:
        raise HandshakeRejected("signature verification failed") from exc
    return node
