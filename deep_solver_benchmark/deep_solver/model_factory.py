import os

from agents import OpenAIChatCompletionsModel


def build_agent_model(model_name, openai_client):
    """Build the model object for an agent.

    Anthropic Claude models are routed through LiteLLM (set ANTHROPIC_API_KEY);
    every other model name goes through the OpenAI-compatible client, which also
    covers vLLM or other local endpoints via OPENAI_BASE_URL.
    """
    name = (model_name or "").lower()
    if name.startswith("anthropic/") or "claude" in name:
        from agents.extensions.models.litellm_model import LitellmModel

        litellm_name = model_name if "/" in model_name else f"anthropic/{model_name}"
        return LitellmModel(model=litellm_name, api_key=os.getenv("ANTHROPIC_API_KEY"))
    return OpenAIChatCompletionsModel(model=model_name, openai_client=openai_client)
