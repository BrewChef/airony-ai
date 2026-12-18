import json
import os
import selectors
import subprocess
import sys
import time
import uuid
from pathlib import Path

CONFIG = Path(__file__).resolve().with_name(
    "executor-config.json"
)


def execute(code):
    cfg = json.loads(CONFIG.read_text())

    if not isinstance(code, str):
        raise TypeError("Code must be a string")

    data = code.encode("utf-8")

    if len(data) > cfg["max_code_bytes"]:
        raise ValueError("Code limit exceeded")

    docker = cfg["docker"]
    name = "airony-py-" + uuid.uuid4().hex
    limit = cfg["max_output_bytes"]

    start = time.monotonic()
    deadline = start + cfg["timeout_seconds"]

    output = {
        "stdout": bytearray(),
        "stderr": bytearray()
    }

    status = "executor_error"
    exit_code = None
    cleanup_ok = False
    error = None
    proc = None

    cmd = [
        docker, "create", "-i",
        "--name", name,
        "--pull=never",
        "--network", cfg["network"],
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size="
        + cfg["tmpfs_size"] + ",mode=1777",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges:true",
        "--cpus", str(cfg["cpus"]),
        "--memory", cfg["memory"],
        "--memory-swap", cfg["memory_swap"],
        "--pids-limit", str(cfg["pids_limit"]),
        "--user", cfg["user"],
        "--log-driver", "none",
        cfg["image"],
        "python", "-"
    ]

    try:
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            timeout=max(
                0.01, deadline - time.monotonic()
            )
        )

        proc = subprocess.Popen(
            [docker, "start", "-ai", name],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )

        with selectors.DefaultSelector() as sel:
            for stream, label in (
                (proc.stdout, "stdout"),
                (proc.stderr, "stderr")
            ):
                os.set_blocking(stream.fileno(), False)
                sel.register(
                    stream, selectors.EVENT_READ, label
                )

            os.set_blocking(proc.stdin.fileno(), False)
            sel.register(
                proc.stdin,
                selectors.EVENT_WRITE,
                "stdin"
            )

            pending = memoryview(data)

            while sel.get_map():
                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    status = "timeout"
                    break

                for key, _ in sel.select(remaining):
                    stream, label = key.fileobj, key.data

                    if label == "stdin":
                        try:
                            if pending:
                                written = os.write(
                                    stream.fileno(),
                                    pending[:4096]
                                )
                                pending = pending[written:]
                        except BrokenPipeError:
                            pending = pending[len(pending):]
                        except BlockingIOError:
                            continue

                        if not pending:
                            sel.unregister(stream)
                            stream.close()

                    else:
                        try:
                            chunk = os.read(
                                stream.fileno(), 8192
                            )
                        except BlockingIOError:
                            continue

                        if not chunk:
                            sel.unregister(stream)
                            stream.close()
                            continue

                        room = limit - sum(
                            map(len, output.values())
                        )

                        output[label].extend(chunk[:room])

                        if len(chunk) > room:
                            status = "output_limit"
                            break

                if status in ("timeout", "output_limit"):
                    break

            else:
                exit_code = proc.wait(
                    timeout=max(
                        0.01, deadline - time.monotonic()
                    )
                )

                status = (
                    "ok" if exit_code == 0 else "code_error"
                )

    except subprocess.TimeoutExpired:
        status = "timeout"

    except Exception as exc:
        error = str(exc)

    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()

            proc.wait()

            for stream in (
                proc.stdin, proc.stdout, proc.stderr
            ):
                stream.close()

        try:
            removed = subprocess.run(
                [docker, "rm", "-f", name],
                capture_output=True,
                timeout=10
            )
            cleanup_ok = removed.returncode == 0

        except Exception:
            pass

    return {
        "status": status,
        "exit_code": exit_code,
        "stdout": output["stdout"].decode(
            "utf-8", errors="replace"
        ),
        "stderr": output["stderr"].decode(
            "utf-8", errors="replace"
        ),
        "elapsed_seconds": round(
            time.monotonic() - start, 3
        ),
        "cleanup_ok": cleanup_ok,
        "executor_error": error
    }


if __name__ == "__main__":
    cfg = json.loads(CONFIG.read_text())

    raw = sys.stdin.buffer.read(
        cfg["max_code_bytes"] + 1
    )

    if len(raw) > cfg["max_code_bytes"]:
        raise SystemExit("Code limit exceeded")

    result = execute(raw.decode("utf-8"))

    print(json.dumps(result, ensure_ascii=False))

    sys.exit(
        0 if result["status"] == "ok"
        and result["cleanup_ok"] else 1
    )
