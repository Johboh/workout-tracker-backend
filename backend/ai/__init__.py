"""The chat's model: Gemini, Claude, OpenAI, or any server that speaks OpenAI's Chat Completions
(Ollama, LM Studio, vLLM, llama.cpp, OpenRouter ...).

Chosen by the environment. Without a key there is no chat, and nothing else misses it:

    GEMINI_API_KEY | ANTHROPIC_API_KEY | OPENAI_API_KEY    the provider follows from the key
    OPENAI_BASE_URL                                        a compatible server, e.g. http://ollama:11434/v1
    AI_PROVIDER    gemini | claude | openai | compatible   when there are several keys
    AI_MODEL                                               instead of the provider's DEFAULT_MODEL

A provider is a class with the attributes and methods of Provider. A chat's history is a list of the
provider's own messages, as JSON, kept and sent back exactly as they were: signatures and hidden
reasoning in them are only good unchanged.
"""

import importlib
import os

PROVIDERS = {  # name: (module, the variable that turns it on)
    "gemini": ("ai.gemini", "GEMINI_API_KEY"),
    "claude": ("ai.claude", "ANTHROPIC_API_KEY"),
    "compatible": ("ai.compatible", "OPENAI_BASE_URL"),
    "openai": ("ai.openai_api", "OPENAI_API_KEY"),
}


class ProviderError(Exception):
    """The model could not answer; the text is shown to the user."""


class Call:
    """A tool the model wants to use."""

    def __init__(self, id, name, args):
        self.id, self.name, self.args = id, name, args


class Turn:
    """One answer of the model, filled in while it streams."""

    def __init__(self):
        self.messages = []  # to add to the history, as they came
        self.calls = []  # [Call]: to be run, their results are the next message


class Provider:
    LABEL = ""  # as shown to the user
    DEFAULT_MODEL = None
    LEVELS = []  # how hard the model can be told to think; none: not to choose
    DEFAULT_LEVEL = None

    def __init__(self, model, key):
        self.model = model

    def user(self, text):
        """A message of the user's, for the history."""
        raise NotImplementedError

    def assistant(self, text):
        """An answer as plain text, for a history that was begun with another model."""
        raise NotImplementedError

    def results(self, results):
        """[messages] with the tools' results: [(Call, result)]."""
        raise NotImplementedError

    def stream(self, turn, system, tools, history, level, may_call):
        """Yields the answer's text as it comes, and fills in turn. may_call: false for the last
        round, when the model has to answer with what it has. Raises ProviderError."""
        raise NotImplementedError


def _env(name):
    return os.getenv(name, "").strip()


def choose():
    """(provider or None, why there is none or None)."""
    name = _env("AI_PROVIDER").lower()
    if name in ("none", "off"):
        return None, None
    if name and name not in PROVIDERS:
        return None, f"AI_PROVIDER is {name}: it has to be one of {', '.join(PROVIDERS)}."
    if not name:
        name = next((n for n, (_, var) in PROVIDERS.items() if _env(var)), None)
        if not name:
            return None, None
    module, var = PROVIDERS[name]
    if not _env(var):
        return None, f"AI_PROVIDER is {name}, but {var} is not set."
    cls = importlib.import_module(module).Provider
    model = _env("AI_MODEL") or cls.DEFAULT_MODEL
    if not model:
        return None, "AI_MODEL is not set: which of the server's models to use."
    return cls(model, _env("OPENAI_API_KEY") if name == "compatible" else _env(var)), None
