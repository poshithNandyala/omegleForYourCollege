import asyncio
import hashlib
import hmac
import os
import ssl
import struct
import time
from typing import Any, Dict, Optional
from urllib.parse import urlparse

# ---- STUN/TURN health probes (minimal RFC 5389 / RFC 5766 client) ----
# Used by /api/turn-check to prove, from this server's network, that the
# configured STUN servers answer and the TURN credentials produce a real
# relay allocation.

STUN_MAGIC_COOKIE = 0x2112A442
STUN_BINDING_REQUEST = 0x0001
STUN_BINDING_SUCCESS = 0x0101
TURN_ALLOCATE_REQUEST = 0x0003
TURN_ALLOCATE_SUCCESS = 0x0103
STUN_ATTR_USERNAME = 0x0006
STUN_ATTR_MESSAGE_INTEGRITY = 0x0008
STUN_ATTR_ERROR_CODE = 0x0009
STUN_ATTR_REALM = 0x0014
STUN_ATTR_NONCE = 0x0015
STUN_ATTR_REQUESTED_TRANSPORT = 0x0019


def _stun_attr(attr_type: int, value: bytes) -> bytes:
    padding = (4 - len(value) % 4) % 4
    return struct.pack("!HH", attr_type, len(value)) + value + b"\x00" * padding


def _stun_message(
    message_type: int,
    transaction_id: bytes,
    attributes: bytes,
    integrity_key: Optional[bytes] = None,
) -> bytes:
    if integrity_key is not None:
        # The HMAC input uses a length that already counts the 24-byte
        # MESSAGE-INTEGRITY attribute about to be appended.
        hmac_header = (
            struct.pack("!HHI", message_type, len(attributes) + 24, STUN_MAGIC_COOKIE) + transaction_id
        )
        digest = hmac.new(integrity_key, hmac_header + attributes, hashlib.sha1).digest()
        attributes = attributes + _stun_attr(STUN_ATTR_MESSAGE_INTEGRITY, digest)
    header = struct.pack("!HHI", message_type, len(attributes), STUN_MAGIC_COOKIE) + transaction_id
    return header + attributes


def _parse_stun_attributes(payload: bytes) -> Dict[int, bytes]:
    attributes: Dict[int, bytes] = {}
    offset = 0
    while offset + 4 <= len(payload):
        attr_type, attr_length = struct.unpack_from("!HH", payload, offset)
        offset += 4
        attributes.setdefault(attr_type, payload[offset : offset + attr_length])
        offset += attr_length + ((4 - attr_length % 4) % 4)
    return attributes


def _stun_error_detail(attributes: Dict[int, bytes]) -> str:
    raw_error = attributes.get(STUN_ATTR_ERROR_CODE)
    if not raw_error or len(raw_error) < 4:
        return "unknown error"
    code = raw_error[2] * 100 + raw_error[3]
    reason = raw_error[4:].decode("utf-8", "replace").strip()
    return f"{code} {reason}".strip()


def _parse_ice_server_url(url: str) -> Dict[str, Any]:
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host_port = parsed.path or parsed.netloc
    transport = "udp"
    if "transport=tcp" in (parsed.query or "").lower():
        transport = "tcp"
    if scheme == "turns":
        transport = "tls"

    host, separator, port_text = host_port.rpartition(":")
    if separator and port_text.isdigit():
        port = int(port_text)
    else:
        host = host_port
        port = 5349 if scheme == "turns" else 3478

    return {"scheme": scheme, "host": host, "port": port, "transport": transport}


class _StunUdpProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.responses: asyncio.Queue = asyncio.Queue()

    def datagram_received(self, data: bytes, addr) -> None:
        self.responses.put_nowait(data)


async def _open_stun_session(host: str, port: int, transport: str, timeout: float = 5.0):
    """Open one STUN/TURN transport session.

    Returns (request, close) where request() sends a message and awaits the
    response on the SAME connection — required because TURN servers bind the
    auth nonce to the connection that received the challenge.
    """
    if transport == "udp":
        loop = asyncio.get_running_loop()
        udp_transport, protocol = await loop.create_datagram_endpoint(
            _StunUdpProtocol, remote_addr=(host, port)
        )

        async def request(data: bytes) -> bytes:
            udp_transport.sendto(data)
            return await asyncio.wait_for(protocol.responses.get(), timeout)

        async def close() -> None:
            udp_transport.close()

        return request, close

    ssl_context = ssl.create_default_context() if transport == "tls" else None
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=ssl_context), timeout)

    async def request(data: bytes) -> bytes:
        writer.write(data)
        await writer.drain()
        header = await asyncio.wait_for(reader.readexactly(20), timeout)
        (magic_cookie,) = struct.unpack_from("!I", header, 4)
        (body_length,) = struct.unpack_from("!H", header, 2)
        if magic_cookie != STUN_MAGIC_COOKIE or body_length > 4096:
            raise ValueError("endpoint did not answer with STUN (wrong port or intercepted)")
        body = await asyncio.wait_for(reader.readexactly(body_length), timeout)
        return header + body

    async def close() -> None:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

    return request, close


async def check_stun_url(url: str) -> Dict[str, Any]:
    target = _parse_ice_server_url(url)
    started = time.monotonic()
    try:
        request, close = await _open_stun_session(target["host"], target["port"], "udp")
        try:
            response = await request(_stun_message(STUN_BINDING_REQUEST, os.urandom(12), b""))
        finally:
            await close()
        message_type = struct.unpack_from("!H", response, 0)[0]
        ok = message_type == STUN_BINDING_SUCCESS
        return {
            "url": url,
            "kind": "stun",
            "ok": ok,
            "rtt_ms": round((time.monotonic() - started) * 1000),
            "detail": "binding response received" if ok else f"unexpected response 0x{message_type:04x}",
        }
    except Exception as exc:
        return {
            "url": url,
            "kind": "stun",
            "ok": False,
            "rtt_ms": None,
            "detail": f"{type(exc).__name__}: {exc}" or "unreachable",
        }


TURN_REFRESH_REQUEST = 0x0004
STUN_ATTR_LIFETIME = 0x000D

TURN_ERROR_HINTS = {
    "401": "credentials rejected — re-copy username/credential from your TURN provider dashboard",
    "486": "allocation quota reached — upgrade the TURN plan",
    "438": "stale nonce — transient, retry",
    "508": "relay capacity exhausted on the server",
}


def _turn_error_hint(detail: str) -> Optional[str]:
    code = detail.split(" ")[0]
    return TURN_ERROR_HINTS.get(code)


async def check_turn_url(url: str, username: str, credential: str) -> Dict[str, Any]:
    target = _parse_ice_server_url(url)
    started = time.monotonic()
    requested_transport = _stun_attr(STUN_ATTR_REQUESTED_TRANSPORT, struct.pack("!B3x", 17))

    def result(ok: bool, detail: str, with_rtt: bool = True) -> Dict[str, Any]:
        payload = {
            "url": url,
            "kind": "turn",
            "ok": ok,
            "rtt_ms": round((time.monotonic() - started) * 1000) if with_rtt else None,
            "detail": detail,
        }
        hint = None if ok else _turn_error_hint(detail.rsplit(": ", 1)[-1])
        if hint:
            payload["hint"] = hint
        return payload

    try:
        # The whole challenge/response handshake must run on ONE connection:
        # TURN servers bind the nonce they issue to that connection.
        request, close = await _open_stun_session(target["host"], target["port"], target["transport"])
        try:
            first_response = await request(
                _stun_message(TURN_ALLOCATE_REQUEST, os.urandom(12), requested_transport)
            )
            first_type = struct.unpack_from("!H", first_response, 0)[0]
            first_attributes = _parse_stun_attributes(first_response[20:])

            if first_type == TURN_ALLOCATE_SUCCESS:
                return result(True, "relay allocation granted without auth challenge")

            realm = first_attributes.get(STUN_ATTR_REALM)
            nonce = first_attributes.get(STUN_ATTR_NONCE)
            if realm is None or nonce is None:
                return result(False, f"no auth challenge: {_stun_error_detail(first_attributes)}")

            integrity_key = hashlib.md5(b":".join([username.encode(), realm, credential.encode()])).digest()
            auth_attributes = (
                _stun_attr(STUN_ATTR_USERNAME, username.encode())
                + _stun_attr(STUN_ATTR_REALM, realm)
                + _stun_attr(STUN_ATTR_NONCE, nonce)
            )
            second_response = await request(
                _stun_message(
                    TURN_ALLOCATE_REQUEST,
                    os.urandom(12),
                    requested_transport + auth_attributes,
                    integrity_key=integrity_key,
                )
            )
            second_type = struct.unpack_from("!H", second_response, 0)[0]
            second_attributes = _parse_stun_attributes(second_response[20:])

            if second_type != TURN_ALLOCATE_SUCCESS:
                return result(False, f"allocation rejected: {_stun_error_detail(second_attributes)}")

            # Release the allocation immediately (Refresh with lifetime 0) so
            # health checks do not pile up allocations on the relay.
            try:
                await request(
                    _stun_message(
                        TURN_REFRESH_REQUEST,
                        os.urandom(12),
                        _stun_attr(STUN_ATTR_LIFETIME, struct.pack("!I", 0)) + auth_attributes,
                        integrity_key=integrity_key,
                    )
                )
            except Exception:
                pass
            return result(True, "relay allocation granted (credentials valid)")
        finally:
            await close()
    except Exception as exc:
        return result(False, f"{type(exc).__name__}: {exc}" or "unreachable", with_rtt=False)
