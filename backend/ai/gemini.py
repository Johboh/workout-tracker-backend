"""Google's Gemini. https://ai.google.dev/gemini-api/docs/function-calling"""

import json

import ai


class Provider(ai.Provider):
    LABEL = "Gemini"
    DEFAULT_MODEL = "gemini-helium"
    LEVELS = ["minimal", "low", "medium", "high", "xhigh"]
    DEFAULT_LEVEL = "medium"

    def __init__(self, model, key, base_url=None):
        super().__init__(model, key)
        from google import genai
        from google.genai import types

        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(base_url=base_url))

    def user(self, text):
        return {"role": "user", "parts": [{"text": text}]}

    def assistant(self, text):
        return {"role": "model", "parts": [{"text": text}]}

    def results(self, results):
        # Each carries its call's id: the model matches them by it.
        return [
            {
                "role": "user",
                "parts": [
                    {"function_response": {"id": c.id, "name": c.name, "response": {"result": r}}} for c, r in results
                ],
            }
        ]

    def stream(self, turn, system, tools, history, level, may_call):
        from google.genai import errors, types

        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t["name"], description=t["description"], parameters_json_schema=t["parameters"]
                        )
                        for t in tools
                    ]
                )
            ],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="AUTO" if may_call else "NONE")
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=types.ThinkingConfig(thinking_level=level.upper()),
        )
        contents = [types.Content.model_validate_json(json.dumps(m)) for m in history]
        parts = []
        try:
            for chunk in self.client.models.generate_content_stream(model=self.model, contents=contents, config=config):
                found = chunk.candidates[0].content if chunk.candidates else None
                for p in (found.parts if found else None) or []:
                    parts.append(p)  # kept as it is: thought signatures must go back unchanged
                    if p.function_call:
                        c = p.function_call
                        turn.calls.append(ai.Call(c.id, c.name, dict(c.args or {})))
                    elif p.text and not p.thought:
                        yield p.text
        except errors.APIError as e:
            raise ai.ProviderError(f"Gemini error {e.code}: {e.message}") from e
        turn.messages = [json.loads(types.Content(role="model", parts=parts).model_dump_json(exclude_none=True))]
