# JSONL import format

`meeple ingest jsonl <path>` reads a newline-delimited JSON file. Each line is one of three record types: `contact`, `conversation`, or `message`. Order doesn't matter — meeple buffers everything and inserts in dependency order.

## Schema

### contact

```jsonc
{
  "type": "contact",
  "platform_user_id": "alice",        // unique within this import
  "display_name": "Alice Smith",      // optional
  "handle": "alice@example.com",      // optional, used for identity resolution
  "extra": {"any": "json"}            // optional
}
```

`handle` is what identity resolution merges on. Email-shaped or phone-shaped handles get cross-platform-merged with iMessage/Gmail data automatically.

### conversation

```jsonc
{
  "type": "conversation",
  "platform_conversation_id": "thread-1",
  "name": "Trip planning",            // optional, used as the title
  "is_group": true,                   // optional, default false
  "extra": {"members": ["alice","bob"]}
}
```

### message

```jsonc
{
  "type": "message",
  "platform_message_id": "m1",        // dedup key
  "content": "hi everyone",           // text body
  "content_type": "text",             // optional: text|email|event|attachment|...
  "timestamp": "2026-01-01T12:00:00Z",
  "sender_platform_user_id": "alice",
  "platform_conversation_id": "thread-1",
  "is_from_me": false,                // true if it's a message you sent
  "extra": {"subject": "anything"}
}
```

## Tips

- **Idempotent.** Re-running the same JSONL inserts nothing new — `(platform_label, platform_message_id)` is the dedup key.
- **Resumable.** Only messages with `timestamp > max(existing)` get re-checked, so a giant import can be split across runs.
- **Comments.** Lines starting with `#` and blank lines are skipped.
- **Lines must be valid JSON.** A bad line aborts the whole import with a line number — easier to debug than silently skipping.

## Example: Slack export adapter

```python
import json, sys
from pathlib import Path

slack_export = Path(sys.argv[1])  # path to unzipped Slack export dir
out = Path("slack.jsonl").open("w")

users = {u["id"]: u for u in json.loads((slack_export / "users.json").read_text())}
for user in users.values():
    out.write(json.dumps({
        "type": "contact",
        "platform_user_id": user["id"],
        "display_name": user["profile"].get("real_name") or user["name"],
        "handle": user["profile"].get("email"),
    }) + "\n")

for ch_dir in slack_export.iterdir():
    if not ch_dir.is_dir():
        continue
    out.write(json.dumps({
        "type": "conversation",
        "platform_conversation_id": ch_dir.name,
        "name": f"#{ch_dir.name}",
        "is_group": True,
    }) + "\n")
    for day_file in sorted(ch_dir.glob("*.json")):
        for msg in json.loads(day_file.read_text()):
            if not msg.get("user"):
                continue
            out.write(json.dumps({
                "type": "message",
                "platform_message_id": msg["ts"],
                "content": msg.get("text"),
                "timestamp": __import__("datetime").datetime.fromtimestamp(float(msg["ts"]), __import__("datetime").timezone.utc).isoformat(),
                "sender_platform_user_id": msg["user"],
                "platform_conversation_id": ch_dir.name,
            }) + "\n")
```

Then:

```bash
meeple ingest jsonl slack.jsonl --label slack
meeple resolve-identities  # cross-platform merging picks this up
meeple export
```
