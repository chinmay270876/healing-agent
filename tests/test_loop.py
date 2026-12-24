import copy
import json
import tempfile
from pathlib import Path

from agent.loop import run_agent


class Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Usage:
    def __init__(self, i=100, o=50):
        self.input_tokens, self.output_tokens = i, o


class Response:
    def __init__(self, blocks, tokens=(100, 50)):
        self.content, self.usage = blocks, Usage(*tokens)


def text(t):
    return Block(type="text", text=t)


def use(id_, name, **inp):
    return Block(type="tool_use", id=id_, name=name, input=inp)


class ScriptedClient:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        if not self.responses:
            raise RuntimeError("script exhausted")
        return self.responses.pop(0)


class FakeBox:
    def __init__(self):
        self.calls = []

    def call(self, name, args):
        self.calls.append((name, args))
        if name == "edit_file" and args.get("path") == "tests/x.py":
            return "error: protected", True
        return f"result of {name}", False


def run(responses, **kw):
    client, box = ScriptedClient(responses), FakeBox()
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.jsonl"
        result = run_agent(client, "m", "sys", "task", box, path, **kw)
        lines = path.read_text(encoding="utf-8").splitlines()
    return result, client, box, lines


def test_full_loop_ends_with_finish():
    result, client, box, lines = run([
        Response([text("looking"), use("1", "read_file", path="a.py")]),
        Response([use("2", "edit_file", path="a.py", old_str="a", new_str="b")]),
        Response([use("3", "finish", status="fixed", summary="changed a to b")]),
    ])
    assert result.status == "finished"
    assert result.finish_status == "fixed"
    assert result.summary == "changed a to b"
    assert result.steps == 3
    assert result.tokens == 3 * 150
    assert [c[0] for c in box.calls] == ["read_file", "edit_file"]
    assert json.loads(lines[0])["role"] == "user"
    assert len(lines) >= 5


def test_tool_results_are_sent_back_to_the_model():
    _, client, _, _ = run([
        Response([use("1", "read_file", path="a.py")]),
        Response([use("2", "finish", status="cannot_fix", summary="s")]),
    ])
    second_call_messages = client.calls[1]["messages"]
    last = second_call_messages[-1]
    assert last["role"] == "user"
    assert last["content"][0]["type"] == "tool_result"
    assert last["content"][0]["tool_use_id"] == "1"
    assert last["content"][0]["content"] == "result of read_file"
    assert client.calls[0]["tools"] and client.calls[0]["system"] == "sys"


def test_tool_errors_are_returned_to_the_model_and_loop_continues():
    result, client, _, _ = run([
        Response([use("1", "edit_file", path="tests/x.py", old_str="a", new_str="b")]),
        Response([use("2", "finish", status="cannot_fix", summary="protected")]),
    ])
    sent = client.calls[1]["messages"][-1]["content"][0]
    assert sent["is_error"] is True
    assert result.finish_status == "cannot_fix"


def test_several_tool_calls_in_one_turn_all_get_results():
    _, client, box, _ = run([
        Response([use("1", "grep", pattern="x"), use("2", "list_dir", path=".")]),
        Response([use("3", "finish", status="fixed", summary="s")]),
    ])
    results = client.calls[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["1", "2"]
    assert [c[0] for c in box.calls] == ["grep", "list_dir"]


def test_step_limit():
    responses = [Response([use(str(i), "grep", pattern="x")]) for i in range(10)]
    result, _, _, _ = run(responses, max_steps=3)
    assert result.status == "max_steps"
    assert result.steps == 3


def test_token_budget():
    responses = [Response([use(str(i), "grep", pattern="x")], tokens=(400, 200))
                 for i in range(10)]
    result, _, _, _ = run(responses, token_budget=1000)
    assert result.status == "budget"
    assert result.steps == 2


def test_model_that_stops_using_tools_is_nudged_once_then_stalls():
    result, client, _, _ = run([Response([text("hmm")]), Response([text("still hmm")])])
    assert result.status == "stalled"
    assert "finish" in client.calls[1]["messages"][-1]["content"]


def test_nudge_can_recover():
    result, _, _, _ = run([
        Response([text("hmm")]),
        Response([use("1", "finish", status="fixed", summary="ok")]),
    ])
    assert result.status == "finished"


def test_api_error_is_reported_not_raised():
    result, _, _, _ = run([])
    assert result.status == "error"
    assert "script exhausted" in result.summary


def test_empty_text_block_next_to_a_tool_call_is_not_sent_back():
    _, client, _, _ = run([
        Response([text(""), use("1", "grep", pattern="x")]),
        Response([use("2", "finish", status="fixed", summary="ok")]),
    ])
    assistant = client.calls[1]["messages"][1]
    assert assistant["role"] == "assistant"
    assert [b["type"] for b in assistant["content"]] == ["tool_use"]


def test_whitespace_only_text_is_dropped_too():
    _, client, _, _ = run([
        Response([text("  \n"), use("1", "grep", pattern="x")]),
        Response([use("2", "finish", status="fixed", summary="ok")]),
    ])
    assert [b["type"] for b in client.calls[1]["messages"][1]["content"]] == ["tool_use"]


def test_completely_empty_reply_is_nudged_and_never_sent_as_a_turn():
    result, client, _, _ = run([
        Response([]),
        Response([use("1", "finish", status="fixed", summary="ok")]),
    ])
    assert result.status == "finished"
    for message in client.calls[1]["messages"]:
        assert message["content"]


def test_two_empty_replies_in_a_row_stall():
    result, _, _, _ = run([Response([]), Response([])])
    assert result.status == "stalled"
