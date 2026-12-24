"""Anthropic's Claude. https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview"""

import json

import ai

# Claude's safety checks can stop an answer by mistake. The models that have them can hand such a
# question to another Claude model, within the same request.
FALLBACK = "server-side-fallback-2026-07-01"
HAS_FALLBACK = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")


class Provider(ai.Provider):
    LABEL = "Claude"
    DEFAULT_MODEL = "claude-opus-5-6"
    LEVELS = ["low", "medium", "high", "xhigh"]
    DEFAULT_LEVEL = "medium"

    def __init__(self, model, key, base_url=None):
        super().__init__(model, key)
        import anthropic

        self.client = anthropic.Anthropic(api_key=key, base_url=base_url)

    def user(self, text):
        return {"role": "user", "content": text}

    def assistant(self, text):
        return {"role": "assistant", "content": text}

    def results(self, results):
        return [
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": c.id, "content": json.dumps(r, ensure_ascii=False)}
                    | ({"is_error": True} if "error" in r else {})
                    for c, r in results
                ],
            }
        ]

    def stream(self, turn, system, tools, history, level, may_call):
        import anthropic

        more = {"betas": [FALLBACK], "fallbacks": "default"} if self.model.startswith(HAS_FALLBACK) else {}
        try:
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=64000,
                system=system,
                messages=history,
                tools=[
                    {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools
                ],
                tool_choice={"type": "auto" if may_call else "none"},
                thinking={"type": "adaptive"},
                output_config={"effort": level},
                cache_control={"type": "ephemeral"},  # each round sends all of the chat again
                **more,
            ) as stream:
                for event in stream:
                    if event.type == "text":
                        yield event.text
                message = stream.get_final_message()
        except anthropic.APIStatusError as e:
            raise ai.ProviderError(f"Claude error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ai.ProviderError(f"Claude cannot be reached: {e}") from e
        if message.stop_reason == "refusal":
            raise ai.ProviderError("Claude declined to answer this.")
        if message.stop_reason == "max_tokens":
            raise ai.ProviderError("The answer became too long.")
        # Kept as it came: the thinking in it must go back unchanged.
        turn.messages = [{"role": "assistant", "content": message.to_dict()["content"]}]
        if message.stop_reason == "tool_use":
            turn.calls = [ai.Call(b.id, b.name, b.input) for b in message.content if b.type == "tool_use"]
