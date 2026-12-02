"""能力矩阵一致性：每个 profile 必须给全 10 个维度；unsupported 必须有拒绝用例。"""

import pytest
from mathagent.ai.capability import DIMENSIONS
from mathagent.ai.contracts import Capability
from mathagent.ai.errors import LLMError, LLMErrorCode
from mathagent.ai.profiles import OPENAI_COMPATIBLE, ProfileRegistry, base_url_from_env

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
            assert info.value.code is LLMErrorCode.UNSUPPORTED_CAPABILITY


def test_unknown_is_not_a_silent_yes():
    # 拿 openai 档位，只把 vision 退回「没确认过」，其余维度保持实测值
    profile = profile_with(OPENAI_COMPATIBLE, vision=Capability.UNKNOWN)
    caps = profile.capabilities
    assert caps.of("vision") is Capability.UNKNOWN
    assert caps.supports("vision") is False
    # 调用方明确要它时必须拦：unknown 等同于「没确认过」，不能当作可用来静默降级
    with pytest.raises(LLMError) as info:
        caps.require("vision")
    assert info.value.code is LLMErrorCode.UNSUPPORTED_CAPABILITY
    message = getattr(info.value, "user_message", "")
    assert "还不能确认" in message
    assert "看图" in message  # 能力名用中文，B 直接显示给用户


def test_measured_dimensions_are_no_longer_unknown():
    """2026-12-01 用 deepseek-flash 实测过的那几项，不该再挂在 UNKNOWN 上。"""
    caps = OPENAI_COMPATIBLE.capabilities
    for name in ("tools", "json_mode", "vision", "thinking", "usage", "stop", "max_tokens"):
        assert caps.of(name) is Capability.SUPPORTED, name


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
