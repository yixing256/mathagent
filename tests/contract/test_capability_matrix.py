"""能力矩阵一致性：每个 profile 必须给全 10 个维度；unsupported 必须有拒绝用例。"""

import pytest
from mathagent.ai.capability import DIMENSIONS
from mathagent.ai.contracts import Capability
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import (
    OPENAI_COMPATIBLE,
    ProfileRegistry,
    base_url_from_env,
    capabilities_for,
    model_note,
    verified_model,
)

from tests.contract.helpers import profile_with


@pytest.mark.parametrize("profile", ProfileRegistry().all(), ids=lambda p: p.name)
def test_every_profile_declares_every_dimension(profile):
    assert profile.capabilities.missing_dimensions() == []


@pytest.mark.parametrize("profile", ProfileRegistry().all(), ids=lambda p: p.name)
def test_unsupported_dimensions_are_refused(profile):
    for name in DIMENSIONS:
        if profile.capabilities.of(name) is Capability.UNSUPPORTED:
            with pytest.raises(LLMError) as info:
                profile.capabilities.require(name)
            assert info.value.code is LLMErrorCode.INVALID_REQUEST


def test_unknown_is_not_a_silent_yes():
    # 拿 openai 档位，只把 vision 退回「没确认过」，其余维度保持实测值
    profile = profile_with(OPENAI_COMPATIBLE, vision=Capability.UNKNOWN)
    caps = profile.capabilities
    assert caps.of("vision") is Capability.UNKNOWN
    assert caps.supports("vision") is False
    # 调用方明确要它时必须拦：unknown 等同于「没确认过」，不能当作可用来静默降级
    with pytest.raises(LLMError) as info:
        caps.require("vision")
    assert info.value.code is LLMErrorCode.INVALID_REQUEST
    message = getattr(info.value, "user_message", "")
    assert "还不能确认" in message
    assert "看图" in message  # 能力名用中文，B 直接显示给用户


def test_measured_dimensions_are_no_longer_unknown():
    """2026-12-01/03 用 deepseek-flash 实测过的那几项，在模型表里不该再是 UNKNOWN。"""
    caps = capabilities_for(OPENAI_COMPATIBLE, "deepseek-flash")
    for name in ("tools", "json_mode", "vision", "thinking", "usage", "stop", "max_tokens"):
        assert caps.of(name) is Capability.SUPPORTED, name


def test_unmeasured_model_falls_back_to_conservative_protocol_defaults():
    """没实测过的模型不能继承别家的结论：工具、JSON 都该是 unknown。"""
    caps = capabilities_for(OPENAI_COMPATIBLE, "some-other-vendor-model")
    for name in ("tools", "json_mode", "vision", "thinking", "usage"):
        assert caps.of(name) is Capability.UNKNOWN, name
    assert caps.of("stream") is Capability.SUPPORTED, "流式是协议保证的"


def test_model_matching_is_prefix_and_case_insensitive():
    assert verified_model(OPENAI_COMPATIBLE, "DeepSeek-Flash-0901") == "deepseek-flash"
    assert verified_model(OPENAI_COMPATIBLE, "deepseek-chat") == "deepseek-chat"
    assert verified_model(OPENAI_COMPATIBLE, "unknown-model") is None


def test_model_note_tells_b_users_when_model_is_unmeasured():
    assert "测过了" in model_note(OPENAI_COMPATIBLE, "deepseek-flash")
    assert "还没实测过" in model_note(OPENAI_COMPATIBLE, "whatever-1")


def test_base_url_must_be_https():
    env = {"MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "http://example.com/v1"}
    with pytest.raises(LLMError) as info:
        base_url_from_env(OPENAI_COMPATIBLE, env)
    assert "https" in info.value.user_message


def test_localhost_only_with_explicit_flag():
    env = {"MATHAGENT_LLM_BASE_URL_OPENAI_COMPATIBLE": "http://127.0.0.1:8000/v1"}
    assert base_url_from_env(OPENAI_COMPATIBLE, env, allow_insecure_local=True).endswith("/v1")
    with pytest.raises(LLMError):
        base_url_from_env(OPENAI_COMPATIBLE, env)
