"""Minimal RFC 5389 / RFC 5766 responder bound to 127.0.0.1.

Used by the tests and the benchmark to drive server.py's real STUN/TURN probe
code (`check_stun_url`, `check_turn_url`) without any internet access. It
verifies MESSAGE-INTEGRITY independently of server.py, using the long-term
credential key MD5(username ":" realm ":" password) from RFC 5389 §15.4.
"""

import asyncio
import hashlib
import hmac
import struct

from _env import load_server

server = load_server()

STUN_ATTR_XOR_MAPPED_ADDRESS = 0x0020
ALLOCATE_ERROR_RESPONSE = 0x0113
REFRESH_SUCCESS_RESPONSE = 0x0104


def error_code_attr(code: int, reason: bytes) -> bytes:
    return server._stun_attr(server.STUN_ATTR_ERROR_CODE, struct.pack("!HBB", 0, code // 100, code % 100) + reason)


class LoopbackStunTurnServer(asyncio.DatagramProtocol):
    REALM = b"campuslink.test"
    NONCE = b"nonce-1234"

    def __init__(self, username: str = "alice", password: str = "s3cret"):
        self.username = username.encode()
        self.key = hashlib.md5(self.username + b":" + self.REALM + b":" + password.encode()).digest()
        self.seen = []

    def connection_made(self, transport):
        self.transport = transport

    def reply(self, addr, message_type: int, txid: bytes, body: bytes = b"") -> None:
        header = struct.pack("!HHI", message_type, len(body), server.STUN_MAGIC_COOKIE) + txid
        self.transport.sendto(header + body, addr)

    def integrity_ok(self, data: bytes, attrs) -> bool:
        mi = attrs.get(server.STUN_ATTR_MESSAGE_INTEGRITY)
        if mi is None or attrs.get(server.STUN_ATTR_USERNAME) != self.username:
            return False
        # MESSAGE-INTEGRITY is the client's last attribute: the HMAC covers
        # every byte before it, with the header length field pointing at the
        # end of the 24-byte MI attribute (i.e. the full message length).
        message_type = struct.unpack_from("!H", data, 0)[0]
        signed = struct.pack("!HH", message_type, len(data) - 20) + data[4:-24]
        return hmac.compare_digest(mi, hmac.new(self.key, signed, hashlib.sha1).digest())

    def datagram_received(self, data: bytes, addr) -> None:
        message_type, length, cookie = struct.unpack_from("!HHI", data, 0)
        if cookie != server.STUN_MAGIC_COOKIE:
            return
        txid = data[8:20]
        attrs = server._parse_stun_attributes(data[20:20 + length])
        self.seen.append(message_type)

        if message_type == server.STUN_BINDING_REQUEST:
            port, ip = addr[1], bytes(int(octet) for octet in addr[0].split("."))
            xor_port = port ^ (server.STUN_MAGIC_COOKIE >> 16)
            xor_ip = bytes(a ^ b for a, b in zip(ip, struct.pack("!I", server.STUN_MAGIC_COOKIE)))
            body = server._stun_attr(STUN_ATTR_XOR_MAPPED_ADDRESS, struct.pack("!BBH", 0, 1, xor_port) + xor_ip)
            self.reply(addr, server.STUN_BINDING_SUCCESS, txid, body)
        elif message_type == server.TURN_ALLOCATE_REQUEST:
            if server.STUN_ATTR_MESSAGE_INTEGRITY not in attrs:
                body = (
                    error_code_attr(401, b"Unauthorized")
                    + server._stun_attr(server.STUN_ATTR_REALM, self.REALM)
                    + server._stun_attr(server.STUN_ATTR_NONCE, self.NONCE)
                )
                self.reply(addr, ALLOCATE_ERROR_RESPONSE, txid, body)
            elif self.integrity_ok(data, attrs) and attrs.get(server.STUN_ATTR_NONCE) == self.NONCE:
                self.reply(addr, server.TURN_ALLOCATE_SUCCESS, txid)
            else:
                self.reply(addr, ALLOCATE_ERROR_RESPONSE, txid, error_code_attr(401, b"Unauthorized"))
        elif message_type == server.TURN_REFRESH_REQUEST:
            lifetime = struct.unpack("!I", attrs[server.STUN_ATTR_LIFETIME])[0]
            if lifetime == 0 and self.integrity_ok(data, attrs):
                self.reply(addr, REFRESH_SUCCESS_RESPONSE, txid)


async def start_loopback_server(**kwargs):
    """Start a responder on an ephemeral loopback port: (transport, protocol, port)."""
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(
        lambda: LoopbackStunTurnServer(**kwargs), local_addr=("127.0.0.1", 0)
    )
    return transport, protocol, transport.get_extra_info("sockname")[1]
