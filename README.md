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

The launcher reads `.env` from this folder and from the agent's home folder at startup. Any
`KEY=value` line works, including the options below. Values already set in your shell take priority.
`.env` is git-ignored.

On first run the launcher copies the agent into its home folder, `~/.entrophy` (set
`ENTROPHY_HOME` to use another folder). Everything the agent changes or builds lives there:
its own `agent.py`, `memory.md`, `tools/`, `.venv/` and saved versions. This project folder stays
exactly as it is in git, so `git pull` never collides with the agent's changes. If you used an older
version that kept these files in the project folder, the first run moves them over.

| Option | What it does |
| --- | --- |
| `--yolo` | Run commands and tools without asking first |
| `--list` | List saved working versions of the agent |
| `--restore N` | Go back to version N from `--list` (0 is the starting version) |
| `--check` | Test the agent's code with one fake Gemini turn (see below) |
| `--recover` | Restore or repair the agent after it breaks its own code (see below) |
| `ENTROPHY_MODEL` | Gemini model to use (default `gemini-3.5-flash-lite`) |
| `ENTROPHY_TIMEOUT` | Seconds a command or tool may run before it is stopped (default 120) |
| `ENTROPHY_HOME` | The agent's home folder (default `~/.entrophy`) |

To start over completely, delete the home folder. To redo only the interview, delete `memory.md` in it.

## Python packages

When the agent proposes a tool, it also recommends packages that make the tool simpler or more
reliable, such as `httpx`, `beautifulsoup4` or `ddgs`, and asks before installing them.

Packages go into a virtual environment at `.venv/` in the agent's home folder, never into your
system Python. The agent records them in `requirements.txt`. When `.venv/` exists, the launcher runs the
agent and its tools with it.

- To rebuild the environment on another machine, in the home folder: `python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt`
- To start over: delete `.venv/`.

## Safety

entrophy runs shell commands and code it writes itself on your machine, with your permissions.
By default it shows you every command, every new tool's code, and every tool call, and waits for `y`.
Read what it asks to run. Use `--yolo` only in a throwaway environment such as a container or VM.

## When it breaks itself

The project has two Python files:

- `agent.py`: the starting agent. The launcher copies it to the home folder, and the agent may
  edit that copy to add features.
- `entrophy.py`: a small launcher that the agent is told never to edit.

Whenever the agent's code has changed, the launcher checks it before starting it. The check runs
the agent in a throwaway folder against a fake Gemini, so it costs nothing and needs no network.
The fake reply asks for a bash command, and the agent must run it, send the result back and print
the next reply. This catches code that no longer starts and code that silently ignores tool calls.
The agent is told to run `python3 entrophy.py --check` after every edit to itself.

Versions that pass are kept in `versions/good/` in the home folder (the last 10). If a version fails,
you get the recovery menu below, with an extra option to start it anyway. The agent is told to undo
its own changes with these versions, never with git.

To go back to an earlier version yourself:

```bash
python3 entrophy.py --list
python3 entrophy.py --restore 2
```

If the agent breaks its code so badly that it crashes, the launcher shows the error. Run:

```bash
python3 entrophy.py --recover
```

You get a menu with three options:

1. **Restore** the last working copy. The broken one is saved in `versions/` first.
2. **Repair**: start the last working copy with a minimal prompt that contains the error, so it can
   fix the broken agent and keep the new features where it can.
3. **Show what changed** between the working copy and the broken one.

With no saved copies, recovery uses the starting version from this project. If `entrophy.py` itself
gets changed, `git checkout entrophy.py` puts it back.

## How tools work

Each tool is two files in `tools/` in the home folder:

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

## Contributing

Issues and pull requests are welcome. The goal is to keep `entrophy.py` small and dependency-free.

## License

MIT. See [LICENSE](LICENSE).
