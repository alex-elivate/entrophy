# entrophy

A tiny agent that starts with one real tool (`bash`) and builds the rest itself.

On first run it interviews you, saves what it learns to `memory.md`, then proposes tools
(web fetch, search, whatever you need) and writes them into `tools/`.

It can also rewrite its own code, and it can recover when it breaks itself.

It has no dependencies beyond Python and talks to Google's Gemini API.

## Run

You need Python 3.9+ and a Google AI API key from https://aistudio.google.com/apikey.

```bash
git clone https://github.com/alex-elivate/entrophy.git
cd entrophy
echo 'GEMINI_API_KEY=your-key' > .env   # or export it, or paste it when asked
python3 entrophy.py
```

The launcher reads `.env` from the entrophy folder at startup. Any `KEY=value` line works,
including the options below. Values already set in your shell take priority. `.env` is git-ignored.

| Option | What it does |
| --- | --- |
| `--yolo` | Run commands and tools without asking first |
| `--recover` | Restore or repair the agent after it breaks its own code (see below) |
| `ENTROPHY_MODEL` | Gemini model to use (default `gemini-3.5-flash-lite`) |
| `ENTROPHY_TIMEOUT` | Seconds a command or tool may run before it is stopped (default 120) |

Delete `memory.md` to start over with a fresh interview.

## Python packages

When the agent proposes a tool, it also recommends packages that make the tool simpler or more
reliable, such as `httpx`, `beautifulsoup4` or `ddgs`, and asks before installing them.

Packages go into a virtual environment at `.venv/` in the entrophy folder, never into your system
Python. The agent records them in `requirements.txt`. When `.venv/` exists, the launcher runs the
agent and its tools with it.

- To rebuild the environment on another machine: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
- To start over: delete `.venv/`.

## Safety

entrophy runs shell commands and code it writes itself on your machine, with your permissions.
By default it shows you every command, every new tool's code, and every tool call, and waits for `y`.
Read what it asks to run. Use `--yolo` only in a throwaway environment such as a container or VM.

## When it breaks itself

The project has two Python files:

- `agent.py`: the agent. It may edit this file to add features.
- `entrophy.py`: a small launcher that the agent is told never to edit.

Each time `agent.py` starts and gets a reply from Gemini, the launcher keeps a copy of it in
`.entrophy/good/` (the last 10 versions). If the agent breaks `agent.py`, the launcher shows the
error. Run:

```bash
python3 entrophy.py --recover
```

You get a menu with three options:

1. **Restore** the last working copy. Your broken `agent.py` is saved in `.entrophy/` first.
2. **Repair**: start the last working copy with a minimal prompt that contains the error, so it can
   fix the broken `agent.py` and keep the new features where it can.
3. **Show what changed** between the working copy and the broken one.

With no saved copies, recovery uses the version in git. If `entrophy.py` itself gets changed,
`git checkout entrophy.py` puts it back.

## How tools work

Each tool is two files in `tools/`:

- `tools/<name>`: any executable script. It gets its arguments as a JSON object on stdin and prints its result to stdout.
- `tools/<name>.json`: the tool's spec, which Gemini sees.

The agent writes both with its built-in `make_tool` tool, and the new tool is available on its next step.
You can also add tools by hand. For example:

`tools/fetch_url`

```python
#!/usr/bin/env python3
import json, sys, urllib.request
args = json.load(sys.stdin)
with urllib.request.urlopen(args["url"], timeout=30) as r:
    print(r.read().decode("utf-8", "replace")[:20000])
```

`tools/fetch_url.json`

```json
{
  "name": "fetch_url",
  "description": "Fetch a web page and return its text.",
  "parameters": {
    "type": "object",
    "properties": { "url": { "type": "string" } },
    "required": ["url"]
  }
}
```

Then run `chmod +x tools/fetch_url`.

`memory.md`, `tools/` and `.env` are git-ignored, so your agent's memory and tools stay local.

## Contributing

Issues and pull requests are welcome. The goal is to keep `entrophy.py` small and dependency-free.

## License

MIT. See [LICENSE](LICENSE).
