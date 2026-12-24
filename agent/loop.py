"""The agent loop: model call, tool execution, repeat, with hard limits."""
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from agent.tools import TOOL_SCHEMAS

NUDGE = "Use the tools to continue, or call finish if you are done."


@dataclass
class AgentResult:
    status: str          # finished | max_steps | budget | stalled | error
    finish_status: str   # fixed | cannot_fix | ''
    summary: str
    steps: int
    tokens: int
    seconds: float

    def to_dict(self) -> dict:
        return asdict(self)


def block_to_dict(block) -> dict:
    kind = getattr(block, "type", "text")
    if kind == "tool_use":
        return {"type": "tool_use", "id": block.id, "name": block.name,
                "input": dict(block.input)}
    return {"type": "text", "text": getattr(block, "text", "")}


def _log(path: Path | None, record: dict) -> None:
    if path is not None:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")


def run_agent(client, model: str, system: str, task: str, toolbox,
              transcript_path: Path | None = None, max_steps: int = 15,
              token_budget: int = 150_000, max_output_tokens: int = 4096) -> AgentResult:
    if transcript_path is not None:
        transcript_path.parent.mkdir(parents=True, exist_ok=True)
    messages: list[dict] = [{"role": "user", "content": task}]
    _log(transcript_path, {"role": "user", "content": task})
    started = time.monotonic()
    tokens, steps, nudged = 0, 0, False
    status, finish_status, summary = "max_steps", "", ""

    for step in range(1, max_steps + 1):
        steps = step
        try:
            response = client.messages.create(
                model=model, max_tokens=max_output_tokens, system=system,
                tools=TOOL_SCHEMAS, messages=messages)
        except Exception as exc:  # network, auth, rate limit, bad model name
            status, summary = "error", f"{type(exc).__name__}: {exc}"
            break
        tokens += response.usage.input_tokens + response.usage.output_tokens
        # The API rejects empty text blocks, so drop them before sending history back.
        blocks = [b for b in (block_to_dict(x) for x in response.content)
                  if b["type"] != "text" or b["text"].strip()]
        if not blocks:  # a completely empty reply cannot be sent back as an assistant turn
            if nudged:
                status = "stalled"
                break
            nudged = True
            messages.append({"role": "user", "content": NUDGE})
            continue
        messages.append({"role": "assistant", "content": blocks})
        _log(transcript_path, {"step": step, "role": "assistant", "content": blocks,
                               "tokens": tokens})

        tool_uses = [b for b in blocks if b["type"] == "tool_use"]
        if not tool_uses:
            if nudged:
                status = "stalled"
                break
            nudged = True
            messages.append({"role": "user", "content": NUDGE})
            continue

        results, finished = [], None
        for use in tool_uses:
            if use["name"] == "finish":
                finished = use["input"]
                results.append({"type": "tool_result", "tool_use_id": use["id"],
                                "content": "Finish recorded."})
                continue
            output, is_error = toolbox.call(use["name"], use["input"])
            results.append({"type": "tool_result", "tool_use_id": use["id"],
                            "content": output, "is_error": is_error})
            _log(transcript_path, {"step": step, "tool": use["name"], "input": use["input"],
                                   "is_error": is_error, "output": output[:2000]})
        messages.append({"role": "user", "content": results})

        if finished is not None:
            status = "finished"
            finish_status = finished.get("status", "")
            summary = finished.get("summary", "")
            break
        if tokens >= token_budget:
            status = "budget"
            break

    return AgentResult(status, finish_status, summary, steps, tokens,
                       round(time.monotonic() - started, 1))
