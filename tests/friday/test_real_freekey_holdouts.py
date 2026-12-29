"""Real free-key lane holdouts (live-verified 2026-12-28).

Live evidence, bounded calls, real keys via secure connector:
lightning planner JSON clean 2.3-4.1s with thinking-off and
empty (reasoning ate budget) without; super-vl Hinglish
correct 3.3s; qwen4 repair diff valid 5.2s; OpenRouter
gemma/glm :free both upstream 429; paid OR refused locally;
unknown NVIDIA model 404. Previous legacy registry was
absent from the live NIM catalogue.
"""
from friday.models.providers.nvidia_provider import (
    NvidiaConfig, NvidiaProvider, usage_reasoning_tokens)
from friday.planner.llm_decomposer import LLMDecomposer


def test_default_model_is_live_catalogue_model():
    assert NvidiaConfig().default_model == \
        "nvidia/nemotron-3.5-lightning-30b-a3b"
    ids = {m.model_id for m in NvidiaProvider.AVAILABLE_MODELS}
    assert NvidiaConfig().default_model in ids


def test_no_stale_models_anywhere_in_registry():
    stale = ("qwen3.5-397b", "mistral-medium", "gpt-oss",
             "llama-guard", "nemotron-mini", "nv-embed-v1",
             "llama-3.2-90b", "phi-4-multimodal")
    for m in NvidiaProvider.AVAILABLE_MODELS:
        assert not any(s in m.model_id for s in stale)


def test_reasoning_token_usage_parsed():
    data = {"usage": {"completion_tokens_details":
                      {"reasoning_tokens": 600}}}
    assert usage_reasoning_tokens(data) == 600
    assert usage_reasoning_tokens({}) == 0
    assert usage_reasoning_tokens(
        {"usage": {"completion_tokens_details":
                   {"reasoning_tokens": True}}}) == 0


def test_planner_prompt_local_and_report_rules():
    prompt = LLMDecomposer.SYSTEM_PROMPT
    assert "NEVER a web search" in prompt
    assert "GENERATE_TEXT" in prompt and "CREATE_FILE" in prompt
    assert "VERIFY_RESULT" in prompt
