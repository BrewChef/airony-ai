import json
import struct


MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


def recv_exact(sock, size):
    data = bytearray()

    while len(data) < size:
        chunk = sock.recv(min(size - len(data), 65536))

        if not chunk:
            raise EOFError("Incomplete IPC message")

        data.extend(chunk)

    return bytes(data)


def recv_json(sock, max_bytes):
    header = recv_exact(sock, 4)
    size = struct.unpack("!I", header)[0]

    if not 0 < size <= max_bytes:
        raise ValueError("Invalid IPC message size")

    payload = recv_exact(sock, size)
    message = json.loads(payload.decode("utf-8"))

    if not isinstance(message, dict):
        raise ValueError("IPC message must be a JSON object")

    return message


def send_json(sock, message, max_bytes):
    if not isinstance(message, dict):
        raise ValueError("IPC message must be a JSON object")

    payload = json.dumps(
        message,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":")
    ).encode("utf-8")

    if not 0 < len(payload) <= max_bytes:
        raise ValueError("Invalid IPC message size")

    sock.sendall(struct.pack("!I", len(payload)))
    sock.sendall(payload)
