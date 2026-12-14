---
description: Open the local Web UI to browse project / global lynx-memory history
allowed-tools: Bash(lynx-memory:*)
---

Start the local Web UI:

```bash
lynx-memory web
```

This will:

- Start a FastAPI server on `127.0.0.1` on a free port
- Open the UI in the system default browser (use `lynx-memory web --no-open` to skip)
- Let the user paginate, run local keyword or relevance search, delete single turns, and tag turns
- Provide a sidebar to switch between project and global history

Remind the user:

- Stop the server with `Ctrl+C`
- The server only listens on `127.0.0.1`; it is not exposed externally
- Default port is `9527`; override with `lynx-memory web --port 8080`, or `--port 0` to let the OS pick a free port

UI delete and tag actions write to the database immediately:

- Delete: `DELETE /api/turns/{scope}/{id}` → marks the turn as deleted
- Tag: `POST /api/turns/{scope}/{id}/tags` → writes to `tags` / `turn_tags`
- Untag: `DELETE /api/turns/{scope}/{id}/tags/{name}` → clears `turn_tags`, then clears `tags` if no other turn uses it

Whatever the user does in the UI is the final state; no extra database commands are needed to sync.
