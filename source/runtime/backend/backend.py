import json
import logging
import os
import socket
import stat
import struct
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent

sys.path.insert(0, str(BASE.parent))
sys.path.insert(0, str(BASE / "integration"))

from ipc import recv_json, send_json, MAX_RESPONSE_BYTES
import integration
from telemetry import log_telemetry


CONFIG = json.loads(
    (BASE / "backend-config.json").read_text()
)

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s %(message)s"
)

log = logging.getLogger("airony-backend")


def validate_request(request):
    if set(request) != {"model", "messages"}:
        raise ValueError("Unsupported request fields")

    alias = request["model"]

    if not isinstance(alias, str):
        raise ValueError("Invalid model")

    if alias not in CONFIG["models"]:
        raise ValueError("Unknown model")

    messages = request["messages"]

    if not isinstance(messages, list) or not messages:
        raise ValueError("Invalid message list")

    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("Invalid message")

        if set(message) - {"role", "content", "images"}:
            raise ValueError("Unsupported message fields")

        if message.get("role") not in (
            "system", "user", "assistant"
        ):
            raise ValueError("Unsupported message role")

        if not isinstance(message.get("content"), str):
            raise ValueError("Invalid message content")

        if "images" in message:
            if message["role"] != "user":
                raise ValueError("Unsupported image role")

            images = message["images"]

            if not isinstance(images, list) or not all(
                isinstance(item, str) for item in images
            ):
                raise ValueError("Invalid images")

    return alias, messages


def process_request(request):
    alias, messages = validate_request(request)
    profile = CONFIG["models"][alias]

    log.info("Starting model: %s", alias)

    result = integration.run(
        messages=messages,
        model=profile["model"],
        think=profile["think"],
        options=profile["options"],
        keep_alive=CONFIG["keep_alive"],
        replace_options=True
    )

    log.info(
        "Completed model: %s, status: %s",
        alias,
        result.get("status")
    )

    try:
        log_telemetry(log, alias, result)
    except Exception as exc:
        log.warning("Telemetry failed: %s", type(exc).__name__)

    if result.get("status") != "ok":
        return {
            "status": "error",
            "error": "Model execution incomplete"
        }

    return {
        "status": "ok",
        "model": alias,
        "answer": result.get("answer"),
        "tool_calls_count": len(result.get("tool_calls", []))
    }


def handle_connection(conn):
    credentials = conn.getsockopt(
        socket.SOL_SOCKET,
        socket.SO_PEERCRED,
        struct.calcsize("3i")
    )

    pid, uid, gid = struct.unpack("3i", credentials)

    if uid != CONFIG["allowed_peer_uid"]:
        log.warning("Rejected peer UID: %s", uid)
        return

    conn.settimeout(
        CONFIG["request_read_timeout_seconds"]
    )

    try:
        request = recv_json(
            conn,
            CONFIG["max_request_bytes"]
        )

        response = process_request(request)

    except ValueError:
        response = {
            "status": "error",
            "error": "Invalid request"
        }

    except Exception as exc:
        log.error("Request failed: %s", type(exc).__name__)

        response = {
            "status": "error",
            "error": "Backend execution failed"
        }

    conn.settimeout(30)

    try:
        send_json(conn, response, MAX_RESPONSE_BYTES)
    except (OSError, ValueError):
        log.warning("Response delivery failed")


def main():
    path = Path(CONFIG["socket_path"])

    if CONFIG["max_concurrent_requests"] != 1:
        raise ValueError("Only serial execution supported")

    if path.exists() or path.is_symlink():
        raise RuntimeError("Socket path already exists")

    os.umask(0o117)

    with socket.socket(
        socket.AF_UNIX, socket.SOCK_STREAM
    ) as server:

        server.bind(str(path))

        try:
            path.chmod(
                int(CONFIG["socket_mode"], 8)
            )

            server.listen(1)

            log.info("Listening on %s", path)

            while True:
                conn, _ = server.accept()

                with conn:
                    try:
                        handle_connection(conn)
                    except OSError:
                        log.warning("IPC connection failed")

        finally:
            if stat.S_ISSOCK(path.lstat().st_mode):
                path.unlink()


if __name__ == "__main__":
    main()
