"""OpenAI's own models, through its Responses API: the newest ones take tools only there.
https://developers.openai.com/api/docs/guides/function-calling"""

import json

import ai


def arguments(text):
    """The arguments of a call; None (which the tool then refuses) when the model wrote no valid JSON."""
    try:
        return json.loads(text or "{}")
    except ValueError:
        return None


class Provider(ai.Provider):
    LABEL = "OpenAI"
    DEFAULT_MODEL = "gpt-6.2-sol"
    LEVELS = ["low", "medium", "high", "xhigh"]
    DEFAULT_LEVEL = "medium"

    def __init__(self, model, key, base_url="https://api.openai.com/v1"):
        super().__init__(model, key)
        import openai

        self.client = openai.OpenAI(api_key=key, base_url=base_url)

    def user(self, text):
        return {"role": "user", "content": text}

    def assistant(self, text):
        return {"role": "assistant", "content": text}

    def results(self, results):
        return [
            {"type": "function_call_output", "call_id": c.id, "output": json.dumps(r, ensure_ascii=False)}
            for c, r in results
        ]

    def stream(self, turn, system, tools, history, level, may_call):
        import openai

        response = None
        try:
            for event in self.client.responses.create(
                model=self.model,
                instructions=system,
                input=history,
                tools=[{"type": "function", "strict": False, **t} for t in tools],
                tool_choice="auto" if may_call else "none",
                reasoning={"effort": level},
                store=False,  # the chat is kept here, not at OpenAI
                stream=True,
            ):
                if event.type == "response.output_text.delta":
                    yield event.delta
                elif event.type == "response.completed":
                    response = event.response
                elif event.type == "response.incomplete":
                    raise ai.ProviderError(f"The answer was cut off: {event.response.incomplete_details.reason}.")
                elif event.type == "response.failed":
                    raise ai.ProviderError(f"OpenAI error: {event.response.error.message}")
                elif event.type == "error":
                    raise ai.ProviderError(f"OpenAI error: {event.message}")
        except openai.APIStatusError as e:
            raise ai.ProviderError(f"OpenAI error {e.status_code}: {e.message}") from e
        except openai.APIConnectionError as e:
            raise ai.ProviderError(f"OpenAI cannot be reached: {e}") from e
        if not response:
            raise ai.ProviderError("The answer was cut off.")
        # All of it, also the reasoning (encrypted): it has to come along with the tools' results.
        turn.messages = [item.model_dump(mode="json", exclude_none=True) for item in response.output]
        turn.calls = [
            ai.Call(i.call_id, i.name, arguments(i.arguments)) for i in response.output if i.type == "function_call"
        ]
