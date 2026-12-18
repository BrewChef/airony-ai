import json


def build_telemetry(alias, report):
    tools = []

    for entry in report["tool_calls"]:
        result = entry["result"]

        tools.append({
            "number": entry["number"],
            "status": result["status"],
            "exit_code": result.get("exit_code"),
            "elapsed_seconds": result.get("elapsed_seconds"),
            "cleanup_ok": result.get("cleanup_ok")
        })

    eval_seconds = report["eval_duration"] / 1_000_000_000
    prompt_seconds = report["prompt_eval_duration"] / 1_000_000_000

    return {
        "model": alias,
        "status": report["status"],
        "elapsed_seconds": report["elapsed_seconds"],
        "ollama_calls": report["api_call_count"],
        "python_calls": len(tools),
        "python_calls_attempted": report["tool_call_count"],
        "python_calls_ok": sum(
            tool["status"] == "ok"
            and tool["exit_code"] == 0
            and tool["cleanup_ok"] is True
            for tool in tools
        ),
        "python_total_seconds": round(sum(
            tool["elapsed_seconds"] or 0
            for tool in tools
        ), 3),
        "ollama_total_seconds": round(
            report["total_duration"] / 1_000_000_000, 3
        ),
        "load_seconds": round(
            report["load_duration"] / 1_000_000_000, 3
        ),
        "prompt_tokens": report["prompt_eval_count"],
        "cached_prompt_tokens": report["prompt_eval_cached_count"],
        "generated_tokens": report["eval_count"],
        "prompt_seconds": round(prompt_seconds, 3),
        "generation_seconds": round(eval_seconds, 3),
        "generation_tokens_per_second": (
            round(report["eval_count"] / eval_seconds, 3)
            if eval_seconds > 0 else None
        ),
        "tools": tools
    }


def log_telemetry(logger, alias, report):
    logger.info(
        "TELEMETRY %s",
        json.dumps(
            build_telemetry(alias, report),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":")
        )
    )
