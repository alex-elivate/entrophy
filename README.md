# entrophy

A tiny agent that starts with one real tool (`bash`) and builds the rest itself.

On first run it interviews you, saves what it learns to `memory.md`, then proposes tools
(web fetch, search, whatever you need) and writes them into `tools/`.

It is one Python file with no dependencies. It talks to Google's Gemini API.

## Run

You need Python 3.9+ and a Google AI API key from https://aistudio.google.com/apikey.

```bash
git clone https://github.com/alex-elivate/entrophy.git
cd entrophy
export GEMINI_API_KEY=your-key   # or it will prompt for one
python3 entrophy.py
```

| Option | What it does |
| --- | --- |
| `--yolo` | Run commands and tools without asking first |
| `ENTROPHY_MODEL` | Gemini model to use (default `gemini-3.5-flash-lite`) |
| `ENTROPHY_TIMEOUT` | Seconds a command or tool may run before it is stopped (default 120) |

Delete `memory.md` to start over with a fresh interview.

## Safety

entrophy runs shell commands and code it writes itself on your machine, with your permissions.
By default it shows you every command, every new tool's code, and every tool call, and waits for `y`.
Read what it asks to run. Use `--yolo` only in a throwaway environment such as a container or VM.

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
