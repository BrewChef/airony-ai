import argparse
from copy import deepcopy
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "integration-config.json"
TOOLS = BASE / "tools.json"
EXECUTOR = BASE.parent / "executor" / "executor.py"


def api_chat(cfg, tools, messages):
    payload = {
        "model": cfg["model"],
        "stream": False,
        "keep_alive": cfg["keep_alive"],
        "messages": messages,
        "tools": tools,
        "options": cfg["options"]
    }

    if cfg.get("think") is not None:
        payload["think"] = cfg["think"]

    request = urllib.request.Request(
        cfg["api_url"],
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(
        request,
        timeout=cfg["api_timeout_seconds"]
    ) as response:
        return json.load(response)


def unload_model(cfg):
    payload = {
        "model": cfg["model"],
        "messages": [],
        "stream": False,
        "keep_alive": 0
    }

    request = urllib.request.Request(
        cfg["api_url"],
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def execute_python(code, cfg):
    if not isinstance(code, str):
        raise ValueError("Python code must be a string")

    if len(code.encode("utf-8")) > 65536:
        raise ValueError("Python code limit exceeded")

    result = subprocess.run(
        [sys.executable, str(EXECUTOR)],
        input=code,
        capture_output=True,
        text=True,
        timeout=cfg["executor_timeout_seconds"],
        shell=False
    )

    data = json.loads(result.stdout)

    if not data.get("cleanup_ok"):
        raise RuntimeError("Executor cleanup failed")

    return data


def model_tool_result(result):
    if result["status"] != "output_limit":
        return result

    limited = result.copy()
    remaining = 1024
    original_sizes = {}

    for field in ("stderr", "stdout"):
        raw = result[field].encode("utf-8")
        original_sizes[field] = len(raw)
        excerpt = raw[:remaining].decode("utf-8", errors="ignore")
        limited[field] = excerpt
        remaining -= len(excerpt.encode("utf-8"))

    limited["output_truncated"] = True
    limited["captured_output_bytes"] = sum(original_sizes.values())
    limited["captured_stdout_bytes"] = original_sizes["stdout"]
    limited["captured_stderr_bytes"] = original_sizes["stderr"]
    limited["model_output_limit_bytes"] = 1024

    return limited


def run(prompt=None, *, model=None, think="inherit",
        options=None, keep_alive=None, replace_options=False,
        messages=None):
    cfg = json.loads(CONFIG.read_text())

    if model is not None:
        cfg["model"] = model

    if think != "inherit":
        cfg["think"] = (
            None if think == "default"
            else False if think == "off"
            else think
        )

    if replace_options:
        cfg["options"] = {}

    if options is not None:
        if not isinstance(options, dict):
            raise ValueError("options must be a dictionary")
        cfg["options"].update(options)

    if keep_alive is not None:
        cfg["keep_alive"] = keep_alive
    tools = json.loads(TOOLS.read_text())

    if messages is None:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Non-empty prompt required")

        messages = [
            {"role": "user", "content": prompt}
        ]

    else:
        if prompt is not None:
            raise ValueError("Use prompt or messages, not both")

        if not isinstance(messages, list) or not messages:
            raise ValueError("Non-empty message list required")

        for message in messages:
            if not isinstance(message, dict):
                raise ValueError("Invalid message")

            if message.get("role") not in (
                "system", "user", "assistant"
            ):
                raise ValueError("Unsupported message role")

            if not isinstance(message.get("content"), str):
                raise ValueError("Invalid message content")

            if "images" in message:
                images = message["images"]

                if not isinstance(images, list) or not all(
                    isinstance(item, str) for item in images
                ):
                    raise ValueError("Invalid images")

        messages = deepcopy(messages)

    initial_messages = deepcopy(messages)

    report = {
        "model": cfg["model"],
        "think": cfg["think"],
        "prompt": prompt,
        "input_messages": initial_messages,
        "options": cfg["options"],
        "api_calls": [],
        "tool_calls": [],
        "status": "incomplete",
        "answer": None,
        "assistant_segments": [],
        "complete_answer": None,
        "error": None
    }

    requested_keep_alive = cfg["keep_alive"]
    unload_after_session = requested_keep_alive == 0

    if unload_after_session:
        cfg["keep_alive"] = "30m"

    report["session"] = {
        "requested_keep_alive": requested_keep_alive,
        "effective_keep_alive": cfg["keep_alive"],
        "unload_after_session": unload_after_session,
        "unload_ok": None,
        "unload_error": None,
        "unload_seconds": None
    }

    started = time.monotonic()
    tool_count = 0

    try:
        for _ in range(cfg["max_tool_calls"] + 1):
            response = api_chat(cfg, tools, messages)
            report["api_calls"].append(response)

            message = response["message"]
            messages.append(message)

            calls = message.get("tool_calls") or []

            content = message.get("content") or ""

            if content.strip():
                report["assistant_segments"].append({
                    "api_call": len(report["api_calls"]),
                    "phase": "intermediate" if calls else "final",
                    "content": content
                })

            if not calls:
                report["answer"] = message.get("content", "")
                report["status"] = (
                    "ok"
                    if response.get("done_reason") == "stop"
                    and report["answer"].strip()
                    else "incomplete"
                )
                break

            if tool_count + len(calls) > cfg["max_tool_calls"]:
                report["status"] = "tool_limit"
                break

            for call in calls:
                function = call["function"]

                if function["name"] != "execute_python":
                    raise ValueError("Unsupported tool")

                arguments = function["arguments"]

                if not isinstance(arguments, dict):
                    raise ValueError("Invalid tool arguments")

                if set(arguments) != {"code"}:
                    raise ValueError("Unexpected tool arguments")

                code = arguments["code"]

                tool_count += 1
                result = execute_python(code, cfg)

                report["tool_calls"].append({
                    "number": tool_count,
                    "call": call,
                    "result": result
                })

                messages.append({
                    "role": "tool",
                    "tool_name": "execute_python",
                    "content": json.dumps(
                        model_tool_result(result), ensure_ascii=False
                    )
                })

                if result["status"] == "executor_error":
                    raise RuntimeError("Executor failure")

    except Exception as exc:
        report["status"] = "integration_error"
        report["error"] = str(exc)

    finally:
        report["elapsed_seconds"] = round(
            time.monotonic() - started, 3
        )

        if unload_after_session:
            unload_started = time.monotonic()

            try:
                result = unload_model(cfg)
                if not result.get("done"):
                    raise RuntimeError("Unload not confirmed")
                if result.get("done_reason") != "unload":
                    raise RuntimeError("Unexpected unload response")
                report["session"]["unload_ok"] = True

            except Exception as exc:
                report["session"]["unload_ok"] = False
                report["session"]["unload_error"] = str(exc)

            finally:
                report["session"]["unload_seconds"] = round(
                    time.monotonic() - unload_started, 3
                )

        report["complete_answer"] = "\n\n".join(
            segment["content"]
            for segment in report["assistant_segments"]
        )

        report["api_call_count"] = len(report["api_calls"])
        report["tool_call_count"] = tool_count

        for field in (
            "total_duration",
            "load_duration",
            "prompt_eval_count",
            "prompt_eval_cached_count",
            "prompt_eval_duration",
            "eval_count",
            "eval_duration"
        ):
            report[field] = sum(
                r.get(field, 0)
                for r in report["api_calls"]
            )

    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Airony Python Integration V3"
    )
    parser.add_argument("--model")
    parser.add_argument(
        "--think",
        choices=("inherit", "default", "off", "low",
                 "high", "xhigh"),
        default="inherit"
    )
    parser.add_argument("--options", type=json.loads)
    parser.add_argument("--replace-options", action="store_true")
    parser.add_argument("--keep-alive", type=json.loads)
    args = parser.parse_args()

    if args.options is not None and not isinstance(args.options, dict):
        parser.error("--options must be a JSON object")

    prompt = sys.stdin.read().strip()

    if not prompt:
        raise SystemExit("Empty prompt")

    result = run(
        prompt,
        model=args.model,
        think=args.think,
        options=args.options,
        keep_alive=args.keep_alive,
        replace_options=args.replace_options
    )

    print(json.dumps(
        result,
        ensure_ascii=False,
        indent=2
    ))

    sys.exit(0 if result["status"] == "ok" else 1)
