# Your data

The backend keeps everything here, unless `DATA_FOLDER` in `.env` says another folder. Git ignores all of
it but these READMEs, so nothing of yours can end up in a commit.

| | |
|---|---|
| `workout-tracker.db` | The database: workouts, your own exercises, chats. Made at the first start. To use one you already have, stop the backend, put the file here with this name, and start it again. |
| [`media/provided/`](media/provided/README.md) | Your exercise videos |
| `media/youtube/` | Pictures for the YouTube videos you have linked. Filled in by the backend. |
| [`app/`](app/README.md) | A release of the app, for the app to update itself |
| `logs/` | Diagnostics logs you have sent from the app. Filled in by the backend. |

Back up this folder: see *Your data* in the [main README](../README.md#your-data).
