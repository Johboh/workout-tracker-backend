"""The chat with each provider (ai/), against a server here that answers like theirs. Run with test.sh."""

# First: it gives the server a database of its own.
import some_library  # noqa: F401

# isort: split
import json
import os
import threading
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import ai
import chat
import main
import tools
from ai import claude, compatible, gemini, openai_api

CALL, HIDDEN = "get_overview", "c2lnbmF0dXJl"  # the signature or encrypted reasoning of an answer


def sse(*events, named=False):
    return "".join((f"event: {e['type']}\n" if named else "") + f"data: {json.dumps(e)}\n\n" for e in events)


def claude_says(text=None):
    def block(n, start, delta):
        return [
            {"type": "content_block_start", "index": n, "content_block": start},
            {"type": "content_block_delta", "index": n, "delta": delta},
            {"type": "content_block_stop", "index": n},
        ]

    if text:
        blocks = block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": text})
    else:
        blocks = block(
            0, {"type": "thinking", "thinking": "", "signature": ""}, {"type": "signature_delta", "signature": HIDDEN}
        ) + block(
            1,
            {"type": "tool_use", "id": "call_1", "name": CALL, "input": {}},
            {"type": "input_json_delta", "partial_json": "{}"},
        )
    message = {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None}
    return sse(
        {"type": "message_start", "message": {**message, "usage": {"input_tokens": 1, "output_tokens": 1}}},
        *blocks,
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn" if text else "tool_use"},
            "usage": {"output_tokens": 5},
        },
        {"type": "message_stop"},
        named=True,
    )


def openai_says(text=None):
    if text:
        content = [{"type": "output_text", "text": text, "annotations": []}]
        output = [{"type": "message", "id": "msg", "role": "assistant", "status": "completed", "content": content}]
    else:
        output = [
            {"type": "reasoning", "id": "rs", "summary": [], "encrypted_content": HIDDEN},
            {"type": "function_call", "id": "fc", "call_id": "call_1", "name": CALL, "arguments": "{}"},
        ]
    response = {"id": "r", "object": "response", "created_at": 1, "model": "x", "status": "completed", "output": output}
    delta = {"type": "response.output_text.delta", "item_id": "msg", "output_index": 0, "content_index": 0}
    return sse(
        *([{**delta, "delta": text, "sequence_number": 1, "logprobs": []}] if text else []),
        {"type": "response.completed", "response": response, "sequence_number": 2},
        named=True,
    )


def compatible_says(text=None):
    if text:
        deltas = [{"content": text[:3]}, {"content": text[3:]}]
    else:
        deltas = [
            {"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": CALL}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": "{"}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]},
        ]
    chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "x"}
    chunks = [{**chunk, "choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in deltas]
    return sse(*chunks) + "data: [DONE]\n\n"


def gemini_says(text=None):
    part = {"text": text} if text else {"functionCall": {"id": "call_1", "name": CALL, "args": {}}}
    if not text:
        part["thoughtSignature"] = HIDDEN
    return sse({"candidates": [{"content": {"role": "model", "parts": [part]}}]})


class Server(BaseHTTPRequestHandler):
    answers, asked = [], []  # what to say next: a text, or a number for an error; and the requests

    def do_POST(self):
        self.asked.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        a = self.answers.pop(0)
        status, body = (a, json.dumps({"error": {"message": "No such model"}})) if isinstance(a, int) else (200, a)
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream" if status == 200 else "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


class Chat(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        Server.answers, Server.asked = [], []
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(setattr, chat, "_provider", None)

    def ask(self, text, chat_id=None):
        """(chat's id, answer, tools used, error) of a question."""
        events = list(chat.run(chat_id, text, None))
        kinds = [e["type"] for e in events]
        self.assertIn(kinds[-1], ("done", "error"))
        return (
            events[0].get("id"),
            "".join(e["text"] for e in events if e["type"] == "text"),
            [e["name"] for e in events if e["type"] == "tool"],
            next((e["message"] for e in events if e["type"] == "error"), None),
        )

    def talk(self, provider, says):
        """A question that needs a tool, and one after it. Returns the bodies of the three requests."""
        chat._provider = provider
        Server.answers = [says(), says("You did none."), says("Really.")]
        cid, *answer = self.ask("How many workouts?")
        self.assertEqual(["You did none.", [CALL], None], answer)
        self.assertEqual((cid, "Really.", [], None), self.ask("Sure?", cid))
        bodies = [b for _, b in Server.asked]
        self.assertIn(HIDDEN if says is not compatible_says else "call_1", json.dumps(bodies[2]))
        self.assertIn("The database is empty", json.dumps(bodies[1]))
        shown = chat.get_chat(cid)["messages"]
        self.assertEqual(["How many workouts?", "You did none.", "Sure?", "Really."], [m["text"] for m in shown])
        return bodies

    def test_claude(self):
        first, second, third = self.talk(claude.Provider("claude-opus-5-6", "key", self.url), claude_says)
        self.assertEqual(["user", "assistant", "user"], [m["role"] for m in second["messages"]])
        self.assertEqual(second["messages"], third["messages"][:3])  # nothing in it may change
        self.assertEqual(first["system"], third["system"])
        self.assertEqual({"effort": "medium"}, first["output_config"])
        self.assertEqual("default", first["fallbacks"])

    def test_openai(self):
        first, second, third = self.talk(openai_api.Provider("gpt-6.2-sol", "key", self.url), openai_says)
        types = [m.get("type") for m in second["input"]]
        self.assertEqual([None, "reasoning", "function_call", "function_call_output"], types)
        self.assertEqual(second["input"], third["input"][:4])
        self.assertFalse(first["store"])

    def test_compatible(self):
        first, second, _ = self.talk(compatible.Provider("some-model", "", self.url), compatible_says)
        self.assertEqual(["system", "user", "assistant", "tool"], [m["role"] for m in second["messages"]])
        self.assertNotIn("reasoning_effort", first)

    def test_gemini(self):
        _, second, third = self.talk(gemini.Provider("gemini-helium", "key", self.url), gemini_says)
        self.assertEqual(["user", "model", "user"], [m["role"] for m in second["contents"]])
        self.assertEqual(second["contents"], third["contents"][:3])

    def test_an_error_is_shown_and_not_sent_again(self):
        for provider in (
            claude.Provider("m", "key", self.url),
            openai_api.Provider("m", "key", self.url),
            compatible.Provider("m", "", self.url),
            gemini.Provider("m", "key", self.url),
        ):
            chat._provider = provider
            Server.answers = [404]
            cid, _, _, error = self.ask("Hello?")
            self.assertIn("404", error)
            self.assertEqual(error, chat.get_chat(cid)["messages"][1]["error"])
            self.assertEqual([], chat._load(cid)[0])

    def test_another_provider_goes_on_with_the_text(self):
        chat._provider = gemini.Provider("m", "key", self.url)
        Server.answers = [gemini_says("Hello."), claude_says("Yes.")]
        cid = self.ask("Hi")[0]
        chat._provider = claude.Provider("m", "key", self.url)
        self.assertEqual("Yes.", self.ask("Still there?", cid)[1])
        sent = Server.asked[-1][1]["messages"]
        self.assertEqual([("user", "Hi"), ("assistant", "Hello.")], [(m["role"], m["content"]) for m in sent[:2]])

    def test_a_history_of_an_older_version(self):
        chat._provider = compatible.Provider("m", "", self.url)
        shown = [{"role": "user", "text": "Hi"}, {"role": "assistant", "text": "Hello."}]
        self.assertEqual(["Hi", "Hello."], [m["content"] for m in chat._history([{"role": "user"}], shown)])


class Choosing(unittest.TestCase):
    def choose(self, **env):
        with mock.patch.dict(
            os.environ, {k: "" for k in ("AI_PROVIDER", "AI_MODEL", *(v for _, v in ai.PROVIDERS.values()))}
        ):
            with mock.patch.dict(os.environ, env):
                p, problem = ai.choose()
        return p and (type(p).__module__, p.model), problem

    def test_off(self):
        self.assertEqual((None, None), self.choose())
        self.assertEqual((None, None), self.choose(GEMINI_API_KEY="k", AI_PROVIDER="none"))

    def test_by_key(self):
        self.assertEqual(("ai.gemini", "gemini-helium"), self.choose(GEMINI_API_KEY="k")[0])
        self.assertEqual(("ai.claude", "claude-opus-5-6"), self.choose(ANTHROPIC_API_KEY="k")[0])
        self.assertEqual(("ai.openai_api", "other"), self.choose(OPENAI_API_KEY="k", AI_MODEL="other")[0])

    def test_by_name(self):
        env = {"GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": "k"}
        self.assertEqual("ai.claude", self.choose(AI_PROVIDER="claude", **env)[0][0])

    def test_a_server_of_ones_own(self):
        env = {"OPENAI_BASE_URL": "http://ollama:11434/v1"}
        self.assertEqual("ai.compatible", self.choose(AI_MODEL="qwen", **env)[0][0])
        self.assertIn("AI_MODEL", self.choose(**env)[1])

    def test_what_is_wrong(self):
        self.assertIn("has to be one of", self.choose(AI_PROVIDER="gpt")[1])
        self.assertIn("OPENAI_API_KEY is not set", self.choose(AI_PROVIDER="openai")[1])


class WithoutAi(unittest.TestCase):
    def test_the_chat_is_off_and_says_so(self):
        self.assertFalse(chat.chat_config()["enabled"])
        self.assertEqual({"chat": False}, main.health()["features"])
        self.assertEqual("error", next(chat.run(None, "Hi", None))["type"])


class Tools(unittest.TestCase):
    def test_what_a_model_is_told(self):
        for d in tools.DEFINITIONS:
            self.assertTrue(d["description"], d["name"])
            self.assertEqual("object", d["parameters"]["type"])
        save = next(d for d in tools.DEFINITIONS if d["name"] == "save_workout")["parameters"]
        self.assertEqual(["name", "blocks"], save["required"])
        self.assertIn("weight", save["$defs"]["PlanSet"]["properties"])

    def test_wrong_arguments_are_told(self):
        self.assertIn("Invalid arguments", tools.run("get_workouts", {"start_date": "2026-01-01"})["error"])
        self.assertIn("Invalid arguments", tools.run("get_overview", {"more": 1})["error"])
        self.assertIn("unknown tool", tools.run("drop_tables", {})["error"])
        self.assertIn("error", tools.run("get_stats", None))

    def test_a_workout_is_saved(self):
        with closing(main.db()) as conn:
            name = conn.execute("SELECT name FROM exercise_library WHERE type = 'strength' LIMIT 1").fetchone()[0]
        blocks = [{"type": "exercise", "exercises": [{"exercise": name, "sets": [{"reps": 5}]}]}]
        self.assertTrue(tools.run("save_workout", {"name": "By the chat", "blocks": blocks}).get("saved"))
        self.assertIn("By the chat", [w["name"] for w in tools.run("get_my_workouts", {})["workouts"]])


if __name__ == "__main__":
    unittest.main()
