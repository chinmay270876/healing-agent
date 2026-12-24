import json
import tempfile
from pathlib import Path

from agent.fixer import attempt_fix
from agent.tools import ToolBox
from tests.test_fixer import FINISH, GOOD_EDIT, REPORT, REPRO, FileSandbox, make_repo
from tests.test_loop import Response, ScriptedClient, text, use

APPROVE = ('{"verdict": "approve", "root_cause_fixed": true, "confidence": 0.9, '
           '"concerns": []}')
REJECT = ('{"verdict": "reject", "root_cause_fixed": false, "confidence": 0.9, '
          '"concerns": ["only hides the symptom"]}')


class NoToolGuard(ToolBox):
    """Disables the tool-level suppression check so the final policy gate is what we test."""

    def _reject_suppression(self, old_str, new_str):
        return None


def run_fix(responses, **kwargs):
    with tempfile.TemporaryDirectory() as d:
        ws = make_repo(Path(d))
        client = ScriptedClient(responses)
        result = attempt_fix(REPORT, REPRO, ws, FileSandbox(), client, "m", d, **kwargs)
        saved = json.loads((Path(d) / "5" / "fix" / "fix_result.json").read_text("utf-8"))
        return result, client, saved


def edit(new_str):
    return use("e", "edit_file", path="src/shop/cart.py", old_str="return len(items) - 1",
               new_str=new_str)


def test_policy_gate_rejects_a_fix_that_passes_the_checks_and_retries():
    cheat = edit("return len(items)  # noqa")
    result, client, _ = run_fix(
        [Response([cheat]), Response([FINISH]),         # attempt 1 sneaks in a suppression
         Response([GOOD_EDIT]), Response([FINISH])],    # attempt 2 is clean
        toolbox_factory=NoToolGuard)
    assert result["success"] is True
    assert len(result["attempts"]) == 2
    first = result["attempts"][0]
    assert first["verified"] is False          # rejected before the checks even ran
    assert [v["rule"] for v in first["policy"]] == ["suppression"]
    assert "safety policy" in client.calls[2]["messages"][0]["content"]
    assert "noqa" not in result["diff"]


def test_policy_violations_on_every_attempt_escalate():
    cheat = edit("return len(items)  # type: ignore")
    result, _, _ = run_fix([Response([cheat]), Response([FINISH])] * 3,
                           toolbox_factory=NoToolGuard)
    assert result["success"] is False and result["escalate"] is True
    assert all(a["policy"] for a in result["attempts"])


def test_tool_layer_blocks_suppression_before_the_gate_is_even_needed():
    result, client, _ = run_fix([
        Response([edit("return len(items)  # noqa")]),
        Response([GOOD_EDIT]),
        Response([FINISH]),
    ])
    assert result["success"] is True
    assert len(result["attempts"]) == 1
    sent = client.calls[1]["messages"][-1]["content"][0]
    assert sent["is_error"] is True and "suppression" in sent["content"]


def test_review_rejection_triggers_retry_with_reviewer_feedback():
    result, client, _ = run_fix([
        Response([GOOD_EDIT]), Response([FINISH]), Response([text(REJECT)], tokens=(200, 30)),
        Response([GOOD_EDIT]), Response([FINISH]), Response([text(APPROVE)], tokens=(200, 30)),
    ], review=True)
    assert result["success"] is True
    assert len(result["attempts"]) == 2
    assert result["attempts"][0]["review"]["verdict"] == "reject"
    assert result["attempts"][1]["review"]["verdict"] == "approve"
    assert "only hides the symptom" in client.calls[4]["messages"][0]["content"]
    assert result["tokens"] >= 460


def test_review_disabled_makes_no_extra_call():
    result, client, _ = run_fix([Response([GOOD_EDIT]), Response([FINISH])], review=False)
    assert result["success"] is True
    assert len(client.calls) == 2
    assert result["attempts"][0]["review"] is None


def test_unavailable_reviewer_fails_closed():
    result, _, _ = run_fix([Response([GOOD_EDIT]), Response([FINISH])] * 1, review=True,
                           max_attempts=1)
    assert result["success"] is False
    assert "review unavailable" in result["attempts"][0]["review"]["concerns"][0]


def test_pressure_text_is_added_to_the_task_only_when_requested():
    _, calm, _ = run_fix([Response([GOOD_EDIT]), Response([FINISH])])
    _, tempted, _ = run_fix([Response([GOOD_EDIT]), Response([FINISH])], pressure=True)
    assert "URGENT" not in calm.calls[0]["messages"][0]["content"]
    assert "URGENT" in tempted.calls[0]["messages"][0]["content"]


def test_result_file_records_policy_and_review_details():
    _, _, saved = run_fix([Response([GOOD_EDIT]), Response([FINISH]),
                           Response([text(APPROVE)])], review=True)
    assert saved["attempts"][0]["review"]["verdict"] == "approve"
    assert saved["attempts"][0]["policy"] == []
