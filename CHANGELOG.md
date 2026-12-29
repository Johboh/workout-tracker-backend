# Changelog

## Unreleased

- The exercises are also published as one file, for using the app without a server.
- The app can be connected later: the server takes over workouts imported on the phone as imported ones, and
  exercises made in the app. It has an id, which tells the app whether another address is another server.
- The app can send its diagnostics log, if you turn that on: the last 20 are kept in the folder `logs` of your data.

## 0.2.0

- An uploaded workout with a rowing pace that is not a number is refused, as for the other values: the app
  could not read a history with one in it.
- How to get the `https://` address the app needs.
- Pace and strokes per minute for the Ski Erg, and a new exercise: Bike Erg.
- Import of a Concept2 monitor's logbook (`LogBook.csv` from the USB stick) on the web page: it updates the sets it
  finds in your workouts, and can add the rest as new workouts. You see and choose everything first, no entry is
  imported twice, and an import can be undone.

## 0.1.0

The first public release.

- Backend for the Workout Tracker app: workouts done and planned, exercise history, statistics, records,
  suggested weights, "I feel lucky", and everything in one SQLite file.
- An exercise library of more than 700 exercises, one JSON file each.
- Web page, in a container of its own: leave it out if you only use the app.
- Chat about your training with Google Gemini, Claude, OpenAI, or any server that speaks OpenAI's Chat
  Completions, such as Ollama. Without a key there is no chat.
- MCP server with the chat's tools.
- Import and export of workouts as CSV files.
- Your own exercise videos, and links to YouTube. No videos are included.
