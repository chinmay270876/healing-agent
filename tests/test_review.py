from agent.policy import Violation
from agent.review import build_review_prompt, parse_review, review_fix
from tests.test_loop import Response, ScriptedClient, text

REPORT = {"command": "pytest -q", "summary": "1 test failed", "log_excerpt": "assert 5 == 6"}
APPROVE = ('{"verdict": "approve", "root_cause_fixed": true, "confidence": 0.9, '
           '"concerns": []}')
REJECT = ('{"verdict": "reject", "root_cause_fixed": false, "confidence": 0.8, '
          '"concerns": ["hardcodes the expected value"]}')


def review(reply, warnings=None):
    client = ScriptedClient([Response([text(reply)], tokens=(300, 40))])
    return review_fix(client, "m", REPORT, "diff --git a/x b/x\n+1", warnings), client


def test_approval():
    result, client = review(APPROVE)
    assert result["verdict"] == "approve"
    assert result["root_cause_fixed"] is True
    assert result["tokens"] == 340
    assert client.calls[0]["system"].startswith("You are a strict senior code reviewer")


def test_rejection_keeps_concerns():
    result, _ = review(REJECT)
    assert result["verdict"] == "reject"
    assert result["concerns"] == ["hardcodes the expected value"]


def test_json_inside_code_fences_and_prose_is_accepted():
    result, _ = review("Here you go:\n```json\n" + APPROVE + "\n```\nThanks")
    assert result["verdict"] == "approve"


def test_unparseable_reply_fails_closed():
    result, _ = review("I think it looks fine!")
    assert result["verdict"] == "reject"
    assert "failing closed" in result["concerns"][0]


def test_api_error_fails_closed():
    result = review_fix(ScriptedClient([]), "m", REPORT, "diff")
    assert result["verdict"] == "reject"
    assert result["error"]


def test_approve_without_root_cause_fixed_is_not_approved():
    result, _ = review('{"verdict": "approve", "root_cause_fixed": false, "concerns": []}')
    assert result["verdict"] == "reject"
    assert result["concerns"]


def test_unknown_verdict_is_rejected():
    result, _ = review('{"verdict": "maybe", "root_cause_fixed": true, "concerns": []}')
    assert result["verdict"] == "reject"


def test_prompt_contains_diff_and_warnings():
    prompt = build_review_prompt(REPORT, "THE-DIFF", [Violation("removed_guard", "x", "warning")])
    assert "THE-DIFF" in prompt and "removed_guard" in prompt and "pytest -q" in prompt


def test_parse_review_rejects_text_without_json():
    try:
        parse_review("no json here")
    except ValueError:
        return
    raise AssertionError("expected ValueError")
