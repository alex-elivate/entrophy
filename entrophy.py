#!/usr/bin/env python3
"""entrophy launcher.

The agent and everything it builds live in a home folder outside this project:
~/.entrophy by default, or ENTROPHY_HOME. On first run the launcher copies the starting
agent.py there. The agent may rewrite its copy. This launcher stays small and the agent is
told never to edit it, so it can always bring back a working agent.

  python3 entrophy.py [--yolo]     start the agent
  python3 entrophy.py --list       list saved working versions of the agent
  python3 entrophy.py --restore N  go back to version N from --list (0 = starting version)
  python3 entrophy.py --recover    restore or repair a broken agent
  python3 entrophy.py --check      test the agent's code with one fake Gemini turn

Whenever the agent's code has changed, the launcher checks it before starting it: one fake
Gemini reply asks for a bash command, and the agent must run it, send the result back and print
the next reply. Only versions that pass are kept in versions/good/.
"""
import difflib, glob, json, os, shutil, subprocess, sys, tempfile, time, traceback

SRC = os.path.dirname(os.path.abspath(__file__))  # this project: launcher + starting agent.py
KEEP = 10
CHECK_REPLY = "entrophy-check: text reply received"
CHECK_TIMEOUT = 60
LEGACY = ["memory.md", "tools", ".venv", "requirements.txt"]  # agent files kept here before
# .env is read from both this project and the home folder, so it stays where you put it.


def set_home(home):
    global HOME, AGENT, STATE, GOOD, LAST_ERROR, VENV
    HOME = os.path.abspath(os.path.expanduser(home))
    AGENT = os.path.join(HOME, "agent.py")
    STATE = os.path.join(HOME, "versions")
    GOOD = os.path.join(STATE, "good")
    LAST_ERROR = os.path.join(STATE, "last_error.txt")
    VENV = os.path.join(HOME, ".venv")


def read(path):
    with open(path) as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def load_dotenv(path):
    """Read KEY=value lines from .env into the environment. Values already set win."""
    if not os.path.exists(path):
        return
    for line in read(path).splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        os.environ.setdefault(key, value)


def starting_version():
    """The agent.py this project ships: the committed copy if this is a git checkout."""
    git = subprocess.run(["git", "-C", SRC, "show", "HEAD:agent.py"], capture_output=True, text=True)
    return git.stdout if git.returncode == 0 else read(os.path.join(SRC, "agent.py"))


def setup_home():
    """Create the home folder on first run, moving in agent files from an older install."""
    if os.path.exists(AGENT):
        left = [f for f in LEGACY + [".entrophy"] if os.path.exists(os.path.join(SRC, f))]
        if left and SRC != HOME:
            print(f"Note: {', '.join(left)} in {SRC} are not used. Your agent lives in {HOME}.")
        return
    os.makedirs(HOME, exist_ok=True)
    moved = []
    if SRC != HOME:
        for name in LEGACY:
            if os.path.exists(os.path.join(SRC, name)) and not os.path.exists(os.path.join(HOME, name)):
                shutil.move(os.path.join(SRC, name), os.path.join(HOME, name))
                moved.append(name)
        old_state = os.path.join(SRC, ".entrophy")  # saved versions from before the home folder
        if os.path.isdir(old_state) and not os.path.exists(STATE):
            shutil.move(old_state, STATE)
            moved.append(".entrophy (now versions/)")
    # An older install kept the agent's own edits in this project's agent.py: carry them over.
    source = read(os.path.join(SRC, "agent.py")) if moved else starting_version()
    write(AGENT, source)
    os.chmod(AGENT, 0o755)
    print(f"entrophy home: {HOME}")
    if moved:
        print(f"Moved from {SRC}: {', '.join(moved)}")


def use_venv():
    """If .venv exists, run inside it: restart with its Python and put its bin first on PATH,
    so the agent and `#!/usr/bin/env python3` tools all see the packages installed there."""
    bin_dir = os.path.join(VENV, "bin")
    python = os.path.join(bin_dir, "python3")
    if not os.path.exists(python):
        return
    os.environ["VIRTUAL_ENV"] = VENV
    if not os.environ.get("PATH", "").startswith(bin_dir + os.pathsep):
        os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
    if os.path.realpath(sys.prefix) != os.path.realpath(VENV):
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(python, [python, os.path.abspath(__file__)] + sys.argv[1:])


def snapshots():
    return sorted(glob.glob(os.path.join(GOOD, "agent-*.py")))  # oldest first


def when(path):
    n = os.path.basename(path)  # agent-YYYYmmdd-HHMMSS.py
    return f"{n[6:10]}-{n[10:12]}-{n[12:14]} {n[15:17]}:{n[17:19]}:{n[19:21]}"


def verified():
    """Has this exact agent.py passed a check before?"""
    src = read(AGENT)
    return any(read(p) == src for p in snapshots())


def save_working():
    src = read(AGENT)
    snaps = snapshots()
    if not snaps or read(snaps[-1]) != src:
        write(os.path.join(GOOD, f"agent-{stamp()}.py"), src)
        for old in snapshots()[:-KEEP]:
            os.remove(old)


def mark_good():
    """The agent calls this once it has started and talked to Gemini."""
    if os.path.exists(LAST_ERROR):
        os.remove(LAST_ERROR)


def fake_gemini():
    """Replace urllib's urlopen with a fake Gemini for --check: the first reply asks for a bash
    command, every later reply is plain text. Each request is logged for check() to read."""
    import io, urllib.request
    log, count = os.environ["ENTROPHY_CHECK_LOG"], [0]

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    def urlopen(req, *args, **kwargs):
        url = getattr(req, "full_url", str(req))
        if ":generateContent" not in url:
            return Reply(b'{"models": []}')
        with open(log, "a") as f:
            f.write(req.data.decode() + "\n")
        count[0] += 1
        part = ({"functionCall": {"name": "bash", "args": {"command": "echo ok > .check-ran"}}}
                if count[0] == 1 else {"text": CHECK_REPLY})
        return Reply(json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]},
                                                  "finishReason": "STOP"}]}).encode())

    urllib.request.urlopen = urlopen


def check(path=None):
    """Run the agent at `path` through one fake turn in a throwaway copy of the home folder.
    Returns None if it works, else what went wrong."""
    path = path or AGENT
    try:
        compile(read(path), path, "exec")
    except SyntaxError:
        return traceback.format_exc(limit=0).strip()
    with tempfile.TemporaryDirectory(prefix="entrophy-check-") as tmp:
        shutil.copy(path, os.path.join(tmp, "agent.py"))
        if os.path.isdir(os.path.join(HOME, "tools")):
            shutil.copytree(os.path.join(HOME, "tools"), os.path.join(tmp, "tools"), symlinks=True)
        if os.path.isdir(VENV):
            os.symlink(VENV, os.path.join(tmp, ".venv"))
        log = os.path.join(tmp, "requests.jsonl")
        env = {k: v for k, v in os.environ.items() if k != "GOOGLE_API_KEY"}
        env.update(ENTROPHY_HOME=tmp, ENTROPHY_CHECK_LOG=log, GEMINI_API_KEY="entrophy-check-fake-key")
        cmd = [sys.executable, os.path.abspath(__file__), "--check-run", "--yolo"]
        try:
            p = subprocess.run(cmd, input="y\n" * 10, capture_output=True, text=True, cwd=tmp,
                               env=env, timeout=CHECK_TIMEOUT, start_new_session=True)
        except subprocess.TimeoutExpired:
            return f"It did not finish within {CHECK_TIMEOUT}s. It may be waiting for input or stuck in a loop."
        out = (p.stdout + p.stderr).strip()
        requests = [json.loads(line) for line in open(log)] if os.path.exists(log) else []
        problems = []
        if not requests:
            problems.append("It never called Gemini.")
        elif not os.path.exists(os.path.join(tmp, ".check-ran")):
            problems.append("It did not run the bash command the model asked for. "
                            "Tool calls in replies are being ignored or failing.")
        elif not any("functionResponse" in part for r in requests[1:]
                     for c in r.get("contents", []) for part in c.get("parts", [])):
            problems.append("It ran the tool but did not send the result back to the model.")
        if requests and CHECK_REPLY not in out:
            problems.append("It did not print the model's text reply.")
        if p.returncode != 0:
            problems.append(f"It exited with code {p.returncode}.")
        if not problems:
            return None
        tail = "\n".join(out.splitlines()[-15:])
        return "\n".join(problems) + (f"\n\nLast output:\n{tail}" if tail else "")


def gate():
    """Before starting the agent, check its code if it changed. Returns True to start it."""
    if verified():
        return True
    print("The agent's code is new or changed. Checking it...", flush=True)
    err = check()
    if err is None:
        save_working()
        print("Check passed.\n")
        return True
    write(LAST_ERROR, err)
    print(f"\nThe agent's code failed its check:\n  " + "\n  ".join(err.splitlines()))
    if not sys.stdin.isatty():
        print("\nRun `python3 entrophy.py --recover` to restore or repair the agent.")
        sys.exit(1)
    return recover(err, allow_start=True)


def run_agent(path, **env):
    env = {"home": HOME, "agent_file": AGENT, "launcher": os.path.abspath(__file__),
           "mark_good": mark_good, "repair": None, **env}
    # Run the agent's code in this process without changing sys.argv[0], so an agent that
    # restarts itself with os.execv(sys.executable, [sys.executable] + sys.argv) comes back
    # through this launcher instead of running its file directly.
    sys.argv[0] = os.path.abspath(__file__)
    os.environ["ENTROPHY_HOME"] = HOME
    os.chdir(HOME)
    try:
        code = compile(read(path), path, "exec")
        exec(code, {"__name__": "__main__", "__file__": path, "__builtins__": __builtins__, "ENTROPHY": env})
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException:
        err = traceback.format_exc()
        if not env["repair"]:
            write(LAST_ERROR, err)
        print(f"\n{err}\nentrophy crashed.", file=sys.stderr)
        if not env["repair"] and sys.stdin.isatty() and ask("Open recovery? [y/N] ") in ("y", "yes"):
            recover()
        else:
            print("Run `python3 entrophy.py --recover` to restore or repair the agent.", file=sys.stderr)
        sys.exit(1)


def problem():
    """Why the agent is broken, if we know."""
    try:
        compile(read(AGENT), AGENT, "exec")
    except FileNotFoundError:
        return "agent.py is missing"
    except SyntaxError:
        return traceback.format_exc(limit=0)
    if os.path.exists(LAST_ERROR) and os.path.getmtime(LAST_ERROR) >= os.path.getmtime(AGENT):
        return read(LAST_ERROR)
    return None


def versions():
    """[(label, source)], newest first; the starting version is always last, as number 0."""
    snaps = list(reversed(snapshots()))
    return [(f"working copy from {when(p)}", read(p)) for p in snaps] + \
           [("starting version from the project", starting_version())]


def replace_agent(source, why):
    """Back up the current agent, then put `source` in its place. Returns the backup path."""
    backup = os.path.join(STATE, f"{why}-{stamp()}.py")
    if os.path.exists(AGENT):
        write(backup, read(AGENT))
    write(AGENT, source)
    os.chmod(AGENT, 0o755)
    return backup


def list_versions():
    current = read(AGENT) if os.path.exists(AGENT) else None
    vs = versions()
    print(f"Agent: {AGENT}\n")
    for i, (label, src) in enumerate(vs[:-1], 1):
        print(f"  {i}) {label}{'  (current)' if src == current else ''}")
    print(f"  0) {vs[-1][0]}{'  (current)' if vs[-1][1] == current else ''}")
    print("\nGo back to one with: python3 entrophy.py --restore N")


def restore(arg):
    vs = versions()
    try:
        n = int(arg) if arg is not None else 1
        label, src = vs[-1] if n == 0 else vs[n - 1]
        if n < 0:
            raise IndexError
    except (ValueError, IndexError):
        print(f"No version {arg!r}. See: python3 entrophy.py --list")
        sys.exit(1)
    backup = replace_agent(src, "replaced")
    print(f"Restored the {label}. The version it replaced is saved at {backup}.")


def ask(prompt):
    try:
        return input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return "q"


def recover(err=None, allow_start=False):
    """Recovery menu. Returns True only if the user chose to start the agent anyway."""
    err = err or problem()
    label, good = versions()[0]
    current = read(AGENT) if os.path.exists(AGENT) else ""
    print("\nentrophy recovery\n")
    print("agent problem:\n  " + "\n  ".join((err or "none found: it compiles and has not crashed since its last change").strip().splitlines()[-8:]))
    print(f"\nLast working version: {label}")
    if good == current:
        print("The agent already matches it. Older versions: python3 entrophy.py --list")
    while True:
        choice = ask("\n  1) restore it (the current agent is backed up first)\n"
                     "  2) repair: run the working version with a minimal prompt to fix the agent\n"
                     "  3) show what changed\n"
                     + ("  4) start it anyway (this version is not saved as working)\n" if allow_start else "")
                     + "  q) quit without changing anything (also Enter, exit, Ctrl-D)\n> ")
        if choice == "1":
            backup = replace_agent(good, "broken")
            print(f"Restored. The broken copy is saved at {backup}.")
            print("Start again with: python3 entrophy.py")
            return
        if choice == "2":
            backup = os.path.join(STATE, f"broken-{stamp()}.py")
            write(backup, current)
            print(f"The broken copy is backed up at {backup}.")
            repair_file = os.path.join(STATE, "repair_agent.py")
            write(repair_file, good)
            run_agent(repair_file, mark_good=lambda: None,
                      repair=err or "The agent does not behave as the user wants. Ask them what is wrong.")
            print("\nRepair session ended.", "The agent still has a problem: run --recover again." if problem()
                  else "Start again with: python3 entrophy.py")
            return
        if choice == "4" and allow_start:
            return True
        if choice == "3":
            diff = difflib.unified_diff(good.splitlines(), current.splitlines(), "working", "agent.py", lineterm="")
            print("\n".join(diff) or "(no differences)")
        elif choice in ("q", "quit", "exit", "/exit", "/quit", ""):
            print("No changes made.")
            return False
        else:
            print(f"Unknown choice {choice!r}. Type 1, 2, 3{', 4' if allow_start else ''} or q.")


if __name__ == "__main__":
    load_dotenv(os.path.join(SRC, ".env"))  # may set ENTROPHY_HOME
    set_home(os.environ.get("ENTROPHY_HOME") or "~/.entrophy")
    setup_home()
    load_dotenv(os.path.join(HOME, ".env"))
    use_venv()
    args = sys.argv[1:]
    if "--list" in args:
        list_versions()
    elif "--restore" in args:
        i = args.index("--restore")
        restore(args[i + 1] if i + 1 < len(args) else None)
    elif "--check-run" in args:  # internal: the child process that check() starts
        fake_gemini()
        run_agent(AGENT, mark_good=lambda: None)
    elif "--check" in args:
        i = args.index("--check")
        target = os.path.abspath(args[i + 1]) if i + 1 < len(args) and not args[i + 1].startswith("-") else AGENT
        err = check(target)
        print("Check passed." if err is None else f"Check failed:\n  " + "\n  ".join(err.splitlines()))
        if err is None and target == AGENT:
            save_working()
        sys.exit(0 if err is None else 1)
    elif "--recover" in args:
        recover()
    elif gate():
        run_agent(AGENT)
