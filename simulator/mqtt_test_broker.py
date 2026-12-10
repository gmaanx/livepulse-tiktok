"""
Lightweight pure-Python asyncio MQTT 3.1.1 broker for local testing and demonstrations.

Supports CONNECT/CONNACK, PUBLISH (QoS 0 and QoS 1 with PUBACK), SUBSCRIBE/SUBACK,
UNSUBSCRIBE/UNSUBACK, PINGREQ/PINGRESP, and DISCONNECT over real TCP sockets.
For production deployments, use Eclipse Mosquitto (see docker-compose.yml).
"""

from __future__ import annotations

import asyncio
import logging
import struct
from typing import Optional

logger = logging.getLogger("livepulse.simulator.mqtt_broker")


def _encode_remaining_length(length: int) -> bytes:
    out = bytearray()
    while True:
        encoded = length % 128
        length //= 128
        if length > 0:
            encoded |= 0x80
        out.append(encoded)
        if length == 0:
            break
    return bytes(out)


async def _read_remaining_length(reader: asyncio.StreamReader) -> int:
    multiplier = 1
    value = 0
    for _ in range(4):
        b = await reader.readexactly(1)
        digit = b[0]
        value += (digit & 127) * multiplier
        multiplier *= 128
        if (digit & 128) == 0:
            return value
    raise ValueError("Malformed MQTT remaining length")


def _topic_matches(pattern: str, topic: str) -> bool:
    if pattern == "#" or pattern == topic:
        return True
    p_parts = pattern.split("/")
    t_parts = topic.split("/")
    for idx, p in enumerate(p_parts):
        if p == "#":
            return True
        if idx >= len(t_parts):
            return False
        if p != "+" and p != t_parts[idx]:
            return False
    return len(p_parts) == len(t_parts)


class _ClientSession:
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer = writer
        self.subscriptions: set[str] = set()
        self.closed = False

    def send(self, packet: bytes) -> None:
        if not self.closed and not self.writer.is_closing():
            self.writer.write(packet)


class LocalMqttBroker:
    """Minimal asyncio MQTT 3.1.1 broker bound to localhost for tests and offline demos."""

    def __init__(self, host: str = "127.0.0.1", port: int = 1883) -> None:
        self.host = host
        self.port = port
        self._server: Optional[asyncio.AbstractServer] = None
        self._clients: set[_ClientSession] = set()
        self._next_packet_id = 1

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle_client, self.host, self.port)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        logger.info("Local MQTT 3.1.1 test broker listening on %s:%d", self.host, self.port)
        return self.port

    async def stop(self) -> None:
        for client in list(self._clients):
            client.closed = True
            try:
                client.writer.close()
                await client.writer.wait_closed()
            except Exception:
                pass
        self._clients.clear()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _build_publish(self, topic: str, payload: bytes, qos: int = 0) -> bytes:
        topic_b = topic.encode("utf-8")
        body = bytearray(struct.pack("!H", len(topic_b)))
        body.extend(topic_b)
        if qos == 1:
            pid = self._next_packet_id
            self._next_packet_id = (self._next_packet_id % 65535) + 1
            body.extend(struct.pack("!H", pid))
        body.extend(payload)
        flags = (qos & 0x03) << 1
        header = bytes([0x30 | flags]) + _encode_remaining_length(len(body))
        return header + bytes(body)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        session = _ClientSession(writer)
        self._clients.add(session)
        try:
            while not session.closed:
                first_byte = await reader.read(1)
                if not first_byte:
                    break
                packet_type = (first_byte[0] >> 4) & 0x0F
                flags = first_byte[0] & 0x0F
                rem_len = await _read_remaining_length(reader)
                body = await reader.readexactly(rem_len) if rem_len > 0 else b""

                if packet_type == 1:  # CONNECT
                    session.send(b"\x20\x02\x00\x00")  # CONNACK accepted
                    await writer.drain()
                elif packet_type == 3:  # PUBLISH
                    qos = (flags >> 1) & 0x03
                    t_len = struct.unpack("!H", body[0:2])[0]
                    topic = body[2 : 2 + t_len].decode("utf-8", errors="replace")
                    pos = 2 + t_len
                    if qos > 0:
                        pkt_id = struct.unpack("!H", body[pos : pos + 2])[0]
                        pos += 2
                        if qos == 1:
                            session.send(b"\x40\x02" + struct.pack("!H", pkt_id))  # PUBACK
                            await writer.drain()
                    payload = body[pos:]
                    await self._fanout(topic, payload)
                elif packet_type == 8:  # SUBSCRIBE
                    pkt_id = struct.unpack("!H", body[0:2])[0]
                    pos = 2
                    grants = bytearray()
                    while pos < len(body):
                        t_len = struct.unpack("!H", body[pos : pos + 2])[0]
                        pos += 2
                        filt = body[pos : pos + t_len].decode("utf-8", errors="replace")
                        pos += t_len
                        req_qos = body[pos] if pos < len(body) else 0
                        pos += 1
                        session.subscriptions.add(filt)
                        grants.append(min(req_qos, 1))
                    suback_body = struct.pack("!H", pkt_id) + bytes(grants)
                    session.send(b"\x90" + _encode_remaining_length(len(suback_body)) + suback_body)
                    await writer.drain()
                elif packet_type == 10:  # UNSUBSCRIBE
                    pkt_id = struct.unpack("!H", body[0:2])[0]
                    pos = 2
                    while pos < len(body):
                        t_len = struct.unpack("!H", body[pos : pos + 2])[0]
                        pos += 2
                        filt = body[pos : pos + t_len].decode("utf-8", errors="replace")
                        pos += t_len
                        session.subscriptions.discard(filt)
                    session.send(b"\xb0\x02" + struct.pack("!H", pkt_id))
                    await writer.drain()
                elif packet_type == 12:  # PINGREQ
                    session.send(b"\xd0\x00")  # PINGRESP
                    await writer.drain()
                elif packet_type == 14:  # DISCONNECT
                    break
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        except Exception as exc:
            logger.debug("MQTT broker client session error: %s", exc)
        finally:
            session.closed = True
            self._clients.discard(session)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _fanout(self, topic: str, payload: bytes) -> None:
        packet = self._build_publish(topic, payload, qos=0)
        for client in list(self._clients):
            if any(_topic_matches(sub, topic) for sub in client.subscriptions):
                try:
                    client.send(packet)
                    await client.writer.drain()
                except Exception:
                    client.closed = True


async def _run_cli() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="LivePulse Local MQTT 3.1.1 Test Broker")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1883)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    broker = LocalMqttBroker(host=args.host, port=args.port)
    await broker.start()
    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        await broker.stop()


if __name__ == "__main__":
    asyncio.run(_run_cli())
