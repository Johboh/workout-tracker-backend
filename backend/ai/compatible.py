"""Any server that speaks OpenAI's Chat Completions, such as Ollama on a computer of your own. The
model has to be one that can use tools."""

import json

import ai
from ai.openai_api import arguments


class Provider(ai.Provider):
    LABEL = "AI"

    def __init__(self, model, key, base_url=None):
        super().__init__(model, key)
        import openai

        # Without a base_url: OPENAI_BASE_URL. Most servers at home want no key, the library does.
        self.client = openai.OpenAI(api_key=key or "none", base_url=base_url)

    def user(self, text):
        return {"role": "user", "content": text}

    def assistant(self, text):
        return {"role": "assistant", "content": text}

    def results(self, results):
        return [
            {"role": "tool", "tool_call_id": c.id, "content": json.dumps(r, ensure_ascii=False)} for c, r in results
        ]

    def stream(self, turn, system, tools, history, level, may_call):
        import openai

        text, calls = "", {}  # calls: {index: {"id", "name", "arguments"}}, which come in pieces
        try:
            for chunk in self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, *history],
                tools=[{"type": "function", "function": t} for t in tools],
                tool_choice="auto" if may_call else "none",
                stream=True,
            ):
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    text += delta.content
                    yield delta.content
                for c in delta.tool_calls or []:
                    call = calls.setdefault(c.index, {"id": "", "name": "", "arguments": ""})
                    call["id"] = c.id or call["id"]
                    if c.function:
                        call["name"] += c.function.name or ""
                        call["arguments"] += c.function.arguments or ""
        except openai.APIStatusError as e:
            raise ai.ProviderError(f"The AI server answered with error {e.status_code}: {e.message}") from e
        except openai.APIConnectionError as e:
            raise ai.ProviderError(f"The AI server cannot be reached: {e}") from e
        message = {"role": "assistant", "content": text}
        if calls:
            for n, c in calls.items():
                c["id"] = c["id"] or f"call_{len(history)}_{n}"
            message["tool_calls"] = [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in calls.values()
            ]
        turn.messages = [message]
        turn.calls = [ai.Call(c["id"], c["name"], arguments(c["arguments"])) for c in calls.values()]
