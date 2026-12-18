import threading
import time
import uuid

from backend_client import request_backend
from messages import convert_messages


class ChatError(Exception):
    def __init__(self, status, message, error_type):
        super().__init__(message)
        self.status = status
        self.error_type = error_type


class ChatProcessor:
    def __init__(self, config):
        self.config = config

        limit = config["max_concurrent_requests"]

        if limit != 1:
            raise ValueError("Only serial execution supported")

        self.lock = threading.BoundedSemaphore(limit)

    def validate(self, request):
        if not isinstance(request, dict):
            raise ChatError(
                400, "Invalid request", "invalid_request_error"
            )

        model = request.get("model")

        if (
            not isinstance(model, str)
            or model not in self.config["models"]
        ):
            raise ChatError(
                404, "Unknown model", "invalid_request_error"
            )

        stream = request.get("stream", False)

        if not isinstance(stream, bool):
            raise ChatError(
                400, "Invalid stream parameter",
                "invalid_request_error"
            )

        if type(request.get("n", 1)) is not int or request.get("n", 1) != 1:
            raise ChatError(
                400, "Only one completion supported",
                "invalid_request_error"
            )

        if request.get("tools") or request.get("functions"):
            raise ChatError(
                400, "External tools not supported",
                "invalid_request_error"
            )

        try:
            messages = convert_messages(request.get("messages"))
        except ValueError as exc:
            raise ChatError(
                400, str(exc), "invalid_request_error"
            ) from None

        return model, messages, stream

    def complete(self, model, messages):
        if not self.lock.acquire(blocking=False):
            raise ChatError(
                429, "Another model request is active",
                "rate_limit_error"
            )

        try:
            result = request_backend(model, messages)

            if result.get("status") != "ok":
                raise ChatError(
                    502, "Backend execution failed", "server_error"
                )

            answer = result.get("answer")

            if not isinstance(answer, str) or not answer.strip():
                raise ChatError(
                    502, "Empty backend response", "server_error"
                )

            if result.get("model") != model:
                raise ChatError(
                    502, "Unexpected backend model", "server_error"
                )

            return {
                "id": "chatcmpl-" + uuid.uuid4().hex,
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model,
                "choices": [{
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": answer
                    },
                    "finish_reason": "stop"
                }]
            }

        except ChatError:
            raise

        except TimeoutError:
            raise ChatError(
                504, "Backend response timeout", "server_error"
            ) from None

        except Exception:
            raise ChatError(
                502, "Backend communication failed", "server_error"
            ) from None

        finally:
            self.lock.release()
