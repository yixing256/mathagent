"""脱敏：日志与报告中不允许出现完整 Key、Bearer 串、手机号。"""

from mathagent.ai.redact import mask_key, redact, redact_mapping

KEY = "sk-fake-fixture-value3210"
PHONE = "13812345678"


def test_mask_key_keeps_last_four_only():
    assert mask_key(KEY) == "****3210"
    assert mask_key("") == ""
    assert mask_key("abc") == "***"


def test_redact_removes_bearer_and_sk_tokens():
    line = f"POST /v1 headers=Bearer {KEY} body=hello"
    out = redact(line)
    assert KEY not in out
    assert "3210" not in out.split("headers=")[1].split("body")[0] or "****" in out


def test_redact_masks_phone():
    out = redact(f"用户 {PHONE} 请求解释")
    assert PHONE not in out
    assert "138****5678" in out


def test_redact_mapping_hides_auth_fields():
    cleaned = redact_mapping(
        {
            "authorization": f"Bearer {KEY}",
            "x-api-key": KEY,
            "url": "https://example.invalid/v1",
            "nested": {"api_key": KEY},
        }
    )
    assert cleaned["authorization"] == "****"
    assert cleaned["x-api-key"] == "****"
    assert cleaned["nested"]["api_key"] == "****"
    assert KEY not in str(cleaned)
