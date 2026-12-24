# A release of the app goes here

Optional. With one here, the Android app sees when it is newer than itself and offers to install it.
Two files:

- the release, such as `workout-tracker-1.2.3.apk`. It has to be signed with the same key as the app on the
  phone.
- `latest.json`, which describes it:

```json
{
  "package": "dev.johboh.workouttracker",
  "version_code": 123,
  "version_name": "1.2.3",
  "size": 21871717,
  "sha256": "the file's SHA-256, in hex",
  "file": "workout-tracker-1.2.3.apk",
  "published_at": "2026-12-24T12:00:00+01:00"
}
```

`notes.json` is optional and lists what is new, oldest first:
`[{"version_code": 123, "note": "Faster start"}]`

The app's own repository has a script that builds a release and writes all of this.
