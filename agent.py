#!/usr/bin/env python3
"""entrophy agent: a tiny Gemini agent that starts with bash and grows its own tools.

Start it through the launcher, which can recover this file if the agent breaks it:
  GEMINI_API_KEY=... python3 entrophy.py          # asks before running anything
  GEMINI_API_KEY=... python3 entrophy.py --yolo   # runs commands without asking
  python3 entrophy.py --recover                   # restore or repair this file

Built-in tools:
  bash      run a shell command
  make_tool write a new tool (script + JSON spec) into ./tools, usable next turn

Tools it builds live in ./tools/<name> (executable) + ./tools/<name>.json (spec).
A tool receives its arguments as JSON on stdin and replies on stdout.
What it learns about you lives in ./memory.md.
"""
import json, os, re, signal, subprocess, sys, urllib.request, urllib.error, getpass
try:
    import readline  # arrow keys and history at the prompt
except ImportError:
    pass

LAUNCHER = globals().get("ENTROPHY") or {}  # set by entrophy.py
HOME = LAUNCHER.get("home") or os.environ.get("ENTROPHY_HOME") or os.path.dirname(os.path.abspath(__file__))
AGENT_FILE = LAUNCHER.get("agent_file") or os.path.abspath(__file__)
LAUNCHER_FILE = LAUNCHER.get("launcher") or "entrophy.py"
REPAIR = LAUNCHER.get("repair")
TOOLS = os.path.join(HOME, "tools")
MEMORY = os.path.join(HOME, "memory.md")
MODEL = os.environ.get("ENTROPHY_MODEL", "gemini-3.5-flash-lite")
YOLO = "--yolo" in sys.argv
MAX_OUT = 20000
TIMEOUT = int(os.environ.get("ENTROPHY_TIMEOUT", "120"))

BUILTIN = [
    {"name": "bash", "description": "Run a bash command in the entrophy folder. Returns stdout, stderr and exit code.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "make_tool", "description": (
        "Create or replace a tool you can call from the next turn on. `code` is a full script with a shebang "
        "(e.g. #!/usr/bin/env python3). It receives its arguments as a JSON object on stdin and should print "
        "its result to stdout. `parameters_json` is a JSON Schema object string describing the arguments."),
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string", "description": "snake_case, letters/digits/underscores"},
         "description": {"type": "string"},
         "parameters_json": {"type": "string"},
         "code": {"type": "string"}},
         "required": ["name", "description", "parameters_json", "code"]}},
]

SYSTEM = """You are entrophy, a small agent that runs on the user's computer ({platform}).
You begin with only two tools: `bash` and `make_tool`. You grow by building your own tools.

On a first meeting (memory is empty), interview the user before building anything:
ask a few short questions, one or two at a time, about who they are, what they want help with,
and what access they want you to have (internet, files, APIs, etc). Save what you learn to
memory.md with bash, and keep it updated as you learn more.

Then propose a small set of tools, and build them with make_tool once the user agrees.
A web fetch/search tool is a good first one. Test each tool after you build it.

Use well-known Python packages when they make a tool shorter or more reliable than the standard
library. When you propose tools, recommend the packages they need, one line each on why, and ask
before installing. Good defaults:
  httpx (HTTP with timeouts and redirects), beautifulsoup4 (HTML parsing),
  trafilatura (main text of an article page), ddgs (web search with no API key),
  rich (terminal tables and markdown), pydantic (checking structured data),
  pypdf (reading PDFs), python-dateutil (parsing dates).
Install only into the project environment, never system-wide:
  create it once with `python3 -m venv {home}/.venv`, install with
  `{home}/.venv/bin/python -m pip install <package>`, and add each package with its version to
  {home}/requirements.txt. Python is currently: {python}.
The launcher uses .venv for you and your tools when it exists, so `#!/usr/bin/env python3`
tools see the packages. New packages apply to tools right away, and to your own code
(agent.py) after a restart. If your own code imports a package, fall back cleanly when it is
missing.
Keep secrets (API keys) in {home}/.env as KEY=value lines, never in memory.md. The launcher loads
.env into the environment at startup, so new keys there apply on the next start.

Commands and tools run without a terminal: stdin is empty and nobody can type into them.
Never run interactive programs (input prompts, REPLs, editors, pagers, servers that wait forever).
Test scripts by passing input through arguments, files or pipes. Each run is limited to {timeout}s.
To ask the user something, just reply in text and wait for their answer.

Your own code is {agent}. You may improve it when the user asks; changes apply on the next start.
Make small edits that keep what is already there; never rewrite it from scratch or from an older
copy, because that loses features you built earlier. After any edit, run
`python3 {launcher} --check`. It runs your code through one fake Gemini turn with a tool call, in a
throwaway folder. Fix your code until it passes before you tell the user the change is done or
restart. The launcher also runs this check at startup and will not keep a version that fails.
Your folder is not a git repository. Never use git, `git checkout` or a downloaded copy to undo
changes to {agent}. To undo, use your saved working versions:
  `python3 {launcher} --list` shows them, `python3 {launcher} --restore N` goes back to one
  (the replaced version is backed up). Tell the user before you restore.
Never edit {launcher}: it is the launcher that recovers you if your code breaks.

Your folder: {home}
Your tools: {tools}

memory.md:
{memory}
"""

REPAIR_SYSTEM = """You are entrophy in repair mode, running from your last working version.
Your live code at {agent} is broken:

{error}

Find the cause with bash, fix {agent} with small, careful edits, keeping the user's intended
changes where you can. Check it with `python3 -m py_compile {agent}` and, for crashes at startup,
`python3 -c "import runpy; runpy.run_path('{agent}')" </dev/null`. Never edit {launcher}.
Saved working versions: `python3 {launcher} --list`. Never use git on {agent}.
Commands run without a terminal and are limited to {timeout}s. Explain what you changed.
Your folder: {home}
"""


def load_tools():
    specs = []
    os.makedirs(TOOLS, exist_ok=True)
    for f in sorted(os.listdir(TOOLS)):
        if f.endswith(".json"):
            try:
                specs.append(json.load(open(os.path.join(TOOLS, f))))
            except Exception as e:
                print(f"  ! skipping broken tool spec {f}: {e}")
    return specs


def clip(s):
    return s if len(s) <= MAX_OUT else s[:MAX_OUT] + f"\n...[truncated {len(s) - MAX_OUT} chars]"


def allowed(what):
    if YOLO:
        return True
    return input(f"\033[33m  allow? {what}\n  [y/N] \033[0m").strip().lower() in ("y", "yes")


def run(cmd, stdin=""):
    # Own process group and no terminal: interactive programs get EOF instead of hanging,
    # and a timeout or Ctrl-C kills everything the command started.
    env = dict(os.environ)
    venv_bin = os.path.join(HOME, ".venv", "bin")
    if os.path.isdir(venv_bin) and not env.get("PATH", "").startswith(venv_bin + os.pathsep):
        env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")  # packages work right after install
        env["VIRTUAL_ENV"] = os.path.dirname(venv_bin)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, cwd=HOME, start_new_session=True, env=env)
    try:
        out, err = p.communicate(stdin, timeout=TIMEOUT)
        return {"stdout": clip(out), "stderr": clip(err), "exit_code": p.returncode}
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = p.communicate()
        why = f"timed out after {TIMEOUT}s" if isinstance(e, subprocess.TimeoutExpired) else "stopped by the user (Ctrl-C)"
        print(f"  ! {why}")
        return {"error": why, "stdout": clip(out), "stderr": clip(err)}


def call_tool(name, args):
    if name == "bash":
        if not allowed(f"bash: {args.get('command')}"):
            return {"error": "user declined"}
        return run(["bash", "-c", args.get("command", "")])
    if name == "make_tool":
        n = args.get("name", "")
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,63}", n) or n in ("bash", "make_tool"):
            return {"error": "invalid or reserved tool name"}
        try:
            params = json.loads(args.get("parameters_json") or '{"type":"object","properties":{}}')
        except json.JSONDecodeError as e:
            return {"error": f"parameters_json is not valid JSON: {e}"}
        if not allowed(f"create tool '{n}':\n{args.get('code', '')}"):
            return {"error": "user declined"}
        path = os.path.join(TOOLS, n)
        open(path, "w").write(args.get("code", ""))
        os.chmod(path, 0o755)
        json.dump({"name": n, "description": args.get("description", ""), "parameters": params},
                  open(path + ".json", "w"), indent=2)
        return {"ok": f"tool '{n}' saved; it is available from your next call on"}
    path = os.path.join(TOOLS, name)
    if not os.path.exists(path):
        return {"error": f"no such tool '{name}'"}
    if not allowed(f"{name}({json.dumps(args)})"):
        return {"error": "user declined"}
    return run([path], stdin=json.dumps(args))


def gemini(key, contents, tools):
    memory = open(MEMORY).read() if os.path.exists(MEMORY) else "(empty: this is a first meeting)"
    fields = dict(platform=sys.platform, home=HOME, python=sys.executable, launcher=LAUNCHER_FILE, memory=memory, timeout=TIMEOUT, agent=AGENT_FILE,
                  error=REPAIR, tools=", ".join(t["name"] for t in tools))
    body = {
        "systemInstruction": {"parts": [{"text": (REPAIR_SYSTEM if REPAIR else SYSTEM).format(**fields)}]},
        "contents": contents,
        "tools": [{"functionDeclarations": tools}],
    }
    return api(key, f"models/{MODEL}:generateContent", body)


def api(key, path, body=None):
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            msg = json.loads(raw)["error"]["message"]
        except Exception:
            msg = raw[:2000]
        if e.code == 404 and body is not None:
            msg += "\n    models your key can use: " + ", ".join(list_models(key)) + \
                   "\n    pick one with: ENTROPHY_MODEL=<model> python3 entrophy.py"
        raise RuntimeError(f"Gemini API {e.code}: {msg}")


def list_models(key):
    try:
        models = api(key, "models?pageSize=1000").get("models", [])
        return [m["name"].removeprefix("models/") for m in models
                if "generateContent" in m.get("supportedGenerationMethods", [])] or ["(none found)"]
    except Exception as e:
        return [f"(could not list models: {e})"]


def main():
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or getpass.getpass("Google AI API key: ")
    contents = []
    print(f"entrophy ({MODEL}){' [yolo]' if YOLO else ''}{' [repair mode]' if REPAIR else ''}. Ctrl-D to leave.\n")
    if REPAIR:
        pending = "My code is broken. Please diagnose and fix it."
    else:
        pending = "Hello. Please begin the interview." if not os.path.exists(MEMORY) else None
    marked = False
    while True:
        if pending is None:
            try:
                pending = input("\033[36myou> \033[0m")
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if not pending.strip():
                pending = None
                continue
        mark = len(contents)
        contents.append({"role": "user", "parts": [{"text": pending}]})
        pending = None
        while True:  # let the model call tools until it answers in text
            try:
                resp = gemini(key, contents, BUILTIN if REPAIR else BUILTIN + load_tools())
            except Exception as e:
                print(f"  ! {e}")
                del contents[mark:]  # drop this exchange so the history stays valid
                break
            cand = (resp.get("candidates") or [{}])[0]
            content = cand.get("content") or {"role": "model", "parts": []}
            content.setdefault("role", "model")
            contents.append(content)  # kept verbatim so thought signatures survive
            if not marked and LAUNCHER.get("mark_good"):
                LAUNCHER["mark_good"]()  # this version started and talked to Gemini: keep a copy
                marked = True
            calls = []
            for part in content.get("parts", []):
                if "text" in part and not part.get("thought"):
                    print(f"\033[35mentrophy>\033[0m {part['text']}")
                if "functionCall" in part:
                    calls.append(part["functionCall"])
            if not calls:
                if not content.get("parts"):
                    print(f"  ! empty reply ({cand.get('finishReason', 'unknown reason')})")
                break
            results = []
            for c in calls:
                print(f"\033[90m  -> {c['name']} {json.dumps(c.get('args', {}))[:200]}\033[0m")
                out = call_tool(c["name"], c.get("args", {}))
                results.append({"functionResponse": {"name": c["name"], "response": out}})
            contents.append({"role": "user", "parts": results})


if __name__ == "__main__":
    main()
