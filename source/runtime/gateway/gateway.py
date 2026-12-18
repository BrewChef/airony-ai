import hmac
import json
import logging
import socket
import time

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from chat import ChatProcessor, ChatError


CONFIG_DIR = Path("/etc/airony")

CONFIG = json.loads(
    (CONFIG_DIR / "gateway-config.json").read_text()
)

API_KEY = (
    CONFIG_DIR / CONFIG["api_key_file"]
).read_text().strip()

if len(bytes.fromhex(API_KEY)) != 32:
    raise RuntimeError("Invalid API key")

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s %(message)s"
)

log = logging.getLogger("airony-gateway")

STARTED = int(time.time())
PROCESSOR = ChatProcessor(CONFIG)


class GatewayHandler(BaseHTTPRequestHandler):

    server_version = "Airony"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        pass

    def send_json_response(self, status, payload):
        data = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False
        ).encode("utf-8")

        self.send_response(status)
        self.send_header(
            "Content-Type", "application/json; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(data)

    def send_api_error(self, status, message, error_type):
        self.send_json_response(status, {
            "error": {
                "message": message,
                "type": error_type,
                "param": None,
                "code": None
            }
        })

    def authorize(self):
        if self.client_address[0] not in CONFIG["allowed_clients"]:
            self.send_api_error(
                403, "Client not allowed", "permission_error"
            )
            return False

        headers = self.headers.get_all("Authorization", [])

        if len(headers) != 1 or not hmac.compare_digest(
            headers[0].encode("utf-8"),
            f"Bearer {API_KEY}".encode("utf-8")
        ):
            self.send_api_error(
                401, "Invalid API key", "authentication_error"
            )
            return False

        return True

    def do_GET(self):
        if not self.authorize():
            return

        if self.path != "/v1/models":
            self.send_api_error(
                404, "Endpoint not found", "invalid_request_error"
            )
            return

        models = [
            {
                "id": alias,
                "object": "model",
                "created": STARTED,
                "owned_by": "airony"
            }
            for alias in CONFIG["models"]
        ]

        self.send_json_response(200, {
            "object": "list",
            "data": models
        })

    def read_request(self):
        if self.headers.get("Transfer-Encoding") is not None:
            raise ChatError(
                400, "Transfer encoding not supported",
                "invalid_request_error"
            )

        lengths = self.headers.get_all("Content-Length", [])

        if len(lengths) != 1:
            raise ChatError(
                411, "Content-Length required",
                "invalid_request_error"
            )

        try:
            length = int(lengths[0])
        except ValueError:
            raise ChatError(
                400, "Invalid Content-Length",
                "invalid_request_error"
            ) from None

        if length <= 0:
            raise ChatError(
                400, "Empty request",
                "invalid_request_error"
            )

        if length > CONFIG["max_request_bytes"]:
            raise ChatError(
                413, "Request too large",
                "invalid_request_error"
            )

        if self.headers.get_content_type() != "application/json":
            raise ChatError(
                415, "JSON content required",
                "invalid_request_error"
            )

        try:
            raw = self.rfile.read(length)

            if len(raw) != length:
                raise ValueError("Incomplete request")

            return json.loads(raw.decode("utf-8"))

        except TimeoutError:
            raise ChatError(
                408, "Request read timeout",
                "invalid_request_error"
            ) from None

        except (ValueError, UnicodeError, RecursionError):
            raise ChatError(
                400, "Invalid JSON request",
                "invalid_request_error"
            ) from None

    def send_sse_response(self, completion):
        self.send_response(200)
        self.send_header(
            "Content-Type", "text/event-stream; charset=utf-8"
        )
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        common = {
            "id": completion["id"],
            "object": "chat.completion.chunk",
            "created": completion["created"],
            "model": completion["model"]
        }

        content = completion["choices"][0]["message"]["content"]

        def emit(delta, finish_reason=None):
            chunk = {
                **common,
                "choices": [{
                    "index": 0,
                    "delta": delta,
                    "finish_reason": finish_reason
                }]
            }

            data = json.dumps(
                chunk, ensure_ascii=False, allow_nan=False
            )

            self.wfile.write(
                ("data: " + data + "\n\n").encode("utf-8")
            )
            self.wfile.flush()

        emit({"role": "assistant", "content": ""})

        for offset in range(0, len(content), 1024):
            emit({"content": content[offset:offset + 1024]})

        emit({}, "stop")
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def do_POST(self):
        if not self.authorize():
            return

        if self.path != "/v1/chat/completions":
            self.send_api_error(
                404, "Endpoint not found",
                "invalid_request_error"
            )
            return

        try:
            request = self.read_request()
            model, messages, stream = PROCESSOR.validate(request)
            completion = PROCESSOR.complete(model, messages)

        except ChatError as exc:
            self.send_api_error(
                exc.status, str(exc), exc.error_type
            )
            return

        try:
            if stream:
                self.send_sse_response(completion)
            else:
                self.send_json_response(200, completion)

        except OSError:
            log.info("Client disconnected during response")



class GatewayServer(ThreadingHTTPServer):
    address_family = socket.AF_INET
    daemon_threads = True
    request_queue_size = 8


def main():
    address = (
        CONFIG["listen_host"],
        CONFIG["listen_port"]
    )

    with GatewayServer(address, GatewayHandler) as server:
        log.info("Listening on %s:%s", *address)
        server.serve_forever()


if __name__ == "__main__":
    main()
