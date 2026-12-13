# Recording the demo GIF

The README shows `docs/demo.gif`: about 45 seconds of Claude Code using the gateway and an
approver handling its write. Record it against a local gateway (Quick start in the README)
with fake data only. Keep API keys off screen: add the MCP server before you start
recording, and paste keys only into the admin sign-in box (a password field).

## Setup (not recorded)

```bash
uv run python -m demo_db.seed                    # fresh, known data
uv run uvicorn gateway.main:app --host 127.0.0.1 --port 8000
claude mcp add --transport http toolbridge http://127.0.0.1:8000/mcp \
  --header "Authorization: Bearer <a sales key>"
```

Have a browser window at <http://127.0.0.1:8000/admin/login> next to the terminal.

## Shots

1. **Read, masked** (Claude Code): *"Which shops in Mandya buy from us? Show their phone
   numbers."* Claude calls `demo_search_customers`; the phone numbers and emails come back
   masked (`+91XXXXXX1234`, `a***@example.com`).
2. **Write becomes a request** (Claude Code): *"Mark order 12 as shipped."* Claude calls
   `demo_update_orders`; the answer is a pending approval with its id, not a change.
3. **Approve** (browser): sign in with an *admin* key, open Approvals, expand the dry-run
   preview of the request from step 2, click Approve, confirm. The card turns into
   "Request N: executed".
4. **Audit** (browser): open Audit log and filter `tool` = `demo_update_orders`: the
   request (`pending_approval`) and the approval (`approved`) rows, with who did each.

## Making the GIF

Record the screen region at 1280×720 or less (macOS: Cmd+Shift+5, "Record Selected
Portion"), then convert, for example with ffmpeg:

```bash
ffmpeg -i demo.mov -vf "fps=10,scale=960:-1:flags=lanczos" -loop 0 docs/demo.gif
```

Keep it under about 5 MB so GitHub shows it inline, then replace the sentence above the
table in the README's Demo section with `![ToolBridge demo](docs/demo.gif)`.
