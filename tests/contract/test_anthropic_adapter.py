from mathagent.ai import anthropic_adapter
from mathagent.ai.contracts import ChunkKind, FinishReason, LLMRequest, Message
from mathagent.ai.profiles import ANTHROPIC_COMPATIBLE

from tests.contract.helpers import read_fixture


def request() -> LLMRequest:
    return LLMRequest(
        messages=(Message("user", "乙 3 批，机时用满"),),
        system="你是解释员",
        max_tokens=None,
        stop=("END",),
        model="claude-like",
        metadata={"run_id": "run-3"},
    )


def test_system_is_its_own_field_not_a_message():
    payload = anthropic_adapter.build_payload(request(), ANTHROPIC_COMPATIBLE)
    assert payload["system"] == "你是解释员"
    assert payload["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "乙 3 批，机时用满"}]}
    ]
    assert "stop_sequences" in payload and "stop" not in payload


def test_max_tokens_is_required_and_filled_from_profile_default():
    payload = anthropic_adapter.build_payload(request(), ANTHROPIC_COMPATIBLE)
    assert payload["max_tokens"] == 600


def test_named_events_are_reassembled():
    chunks = list(anthropic_adapter.parse_stream(read_fixture("anthropic_stream.sse").splitlines()))
    text = "".join(c.text for c in chunks if c.kind is ChunkKind.TEXT_DELTA)
    assert text == "乙用满了 3 批，再多就要加机时。"
    assert chunks[-1].kind is ChunkKind.DONE


def test_usage_and_length_finish_are_mapped():
    chunks = list(anthropic_adapter.parse_stream(read_fixture("anthropic_stream.sse").splitlines()))
    usage = [c.usage for c in chunks if c.usage is not None]
    assert usage[0].input_tokens == 52
    assert any(u.output_tokens == 37 for u in usage)
    assert any(c.finish_reason is FinishReason.LENGTH for c in chunks)


def test_nested_malformed_event_reports_protocol_error():
    import pytest

    from mathagent.ai.errors import LLMError, LLMErrorCode

    with pytest.raises(LLMError) as err:
        list(anthropic_adapter.parse_stream(["event: content_block_delta", 'data: {"delta":42}']))
    assert err.value.code is LLMErrorCode.PROTOCOL


def test_non_numeric_usage_does_not_break_a_valid_response():
    chunks = list(
        anthropic_adapter.parse_stream(
            [
                "event: message_start",
                'data: {"message":{"usage":{"input_tokens":"unknown","output_tokens":2}}}',
                "event: message_stop",
                "data: {}",
            ]
        )
    )
    assert chunks[0].usage.input_tokens is None
    assert chunks[0].usage.output_tokens == 2
    assert chunks[0].usage.total_tokens is None


def test_error_detail_redacts_echoed_credential():
    import pytest

    from mathagent.ai.errors import LLMError

    marker = "sk-fake-redaction-fixture"
    with pytest.raises(LLMError) as err:
        list(
            anthropic_adapter.parse_stream(
                [
                    "event: error",
                    'data: {"error":{"type":"api_error","message":"' + marker + '"}}',
                ]
            )
        )
    assert marker not in str(err.value) and marker not in err.value.detail
