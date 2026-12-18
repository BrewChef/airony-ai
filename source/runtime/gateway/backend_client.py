import socket
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent

sys.path.insert(0, str(BASE.parent))

from ipc import (
    send_json,
    recv_json,
    MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES
)

SOCKET_PATH = "/run/airony/backend.sock"
CONNECT_TIMEOUT = 5
RESPONSE_TIMEOUT = 7200


def request_backend(model, messages):
    request = {
        "model": model,
        "messages": messages
    }

    with socket.socket(
        socket.AF_UNIX, socket.SOCK_STREAM
    ) as sock:

        sock.settimeout(CONNECT_TIMEOUT)
        sock.connect(SOCKET_PATH)

        sock.settimeout(10)
        send_json(sock, request, MAX_REQUEST_BYTES)

        sock.settimeout(RESPONSE_TIMEOUT)
        response = recv_json(sock, MAX_RESPONSE_BYTES)

    return response
