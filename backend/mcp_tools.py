"""MCP server at /mcp (Streamable HTTP, stateless, JSON responses) with the chat's tools.

The functions the chat also gives its model (tools.py): reading the training data and the
exercise library, and creating or replacing the user's own workouts (templates). No login, like
the rest of this API: see the README.
"""

import functools
import json

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

import tools
from version import VERSION

INSTRUCTIONS = """Workout Tracker: the user's training data, logged in their own Workout Tracker
app; some may have been imported from other apps.
Two kinds of workouts: the history (workouts done; read-only) and "My workouts" (templates the
user has created to do later; get_my_workouts, save_workout).

How the data works: weights of dumbbells/kettlebells are per hand, reps of one-sided exercises
per side, exactly as logged. Warm-up sets never count in stats or records. Est. 1RM = Epley
(sets of up to 12 reps). Dates are local, YYYY-MM-DD; a week starts on Monday.

To create a workout: pick exercises with get_exercise_catalog (exact library names; each lists
the inputs its sets take), base weights on get_exercise_history, then call save_workout. If it
returns problems, fix them and call it again. To change one, get it with get_my_workouts and save
it with its workout_id (the whole workout is replaced)."""

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)
TITLES = {
    "get_overview": "Training overview",
    "get_workouts": "Workouts in a date range",
    "get_exercise_history": "History of one exercise",
    "get_personal_records": "Personal records",
    "get_stats": "Statistics for a date range",
    "get_exercise_catalog": "Exercise library",
    "get_my_workouts": "My workouts (templates)",
    "save_workout": "Create or replace one of my workouts",
    "feel_lucky": "Generate an 'I feel lucky' workout",
}


def _tool(fn):
    """The chat tool, with its {"error": ...} results turned into MCP tool errors."""

    @functools.wraps(fn)
    def run(*args, **kwargs):
        res = fn(*args, **kwargs)
        if isinstance(res, dict) and "error" in res:
            raise ToolError(json.dumps(res, ensure_ascii=False))
        return res

    return run


server = MCPServer(name="workout-tracker", title="Workout Tracker", instructions=INSTRUCTIONS, version=VERSION)
for name, fn in tools.TOOLS.items():
    server.add_tool(_tool(fn), name=name, title=TITLES.get(name), annotations=WRITE if name == "save_workout" else READ)

# The app answers POST /mcp itself (no sub-path, no redirect); main.py routes it there.
app = server.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def lifespan_context():
    """Runs the session manager; main.py enters it in the FastAPI lifespan."""
    return server.session_manager.run()
