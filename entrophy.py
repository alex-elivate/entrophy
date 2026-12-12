#!/usr/bin/env python3
"""entrophy launcher.

The agent lives in agent.py and may rewrite itself. This launcher stays small and the agent
is told never to edit it, so it can always bring back a working agent.

  python3 entrophy.py [--yolo]   start the agent
  python3 entrophy.py --recover  restore or repair a broken agent.py

Each time agent.py starts and gets a reply from Gemini, a copy is kept in .entrophy/good/.
"""
import difflib, glob, os, subprocess, sys, time, traceback

HOME = os.path.dirname(os.path.abspath(__file__))
AGENT = os.path.join(HOME, "agent.py")
STATE = os.path.join(HOME, ".entrophy")
GOOD = os.path.join(STATE, "good")
LAST_ERROR = os.path.join(STATE, "last_error.txt")
VENV = os.path.join(HOME, ".venv")
KEEP = 10


def read(path):
    with open(path) as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def load_dotenv(path=os.path.join(HOME, ".env")):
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
        os.execv(python, [python, os.path.abspath(__file__)] + sys.argv[1:])


def snapshots():
    return sorted(glob.glob(os.path.join(GOOD, "agent-*.py")))  # oldest first


def mark_good():
    """agent.py calls this once it has started and talked to Gemini."""
    src = read(AGENT)
    snaps = snapshots()
    if not snaps or read(snaps[-1]) != src:
        write(os.path.join(GOOD, time.strftime("agent-%Y%m%d-%H%M%S.py")), src)
        for old in snapshots()[:-KEEP]:
            os.remove(old)
    if os.path.exists(LAST_ERROR):
        os.remove(LAST_ERROR)


def run_agent(path, **env):
    env = {"home": HOME, "agent_file": AGENT, "mark_good": mark_good, "repair": None, **env}
    # Run the agent's code in this process without changing sys.argv[0], so an agent that
    # restarts itself with os.execv(sys.executable, [sys.executable] + sys.argv) comes back
    # through this launcher instead of running its file directly.
    sys.argv[0] = os.path.abspath(__file__)
    os.environ["ENTROPHY_HOME"] = HOME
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
            print("Run `python3 entrophy.py --recover` to restore or repair agent.py.", file=sys.stderr)
        sys.exit(1)


def problem():
    """Why agent.py is broken, if we know."""
    try:
        compile(read(AGENT), AGENT, "exec")
    except FileNotFoundError:
        return "agent.py is missing"
    except SyntaxError:
        return traceback.format_exc(limit=0)
    if os.path.exists(LAST_ERROR) and os.path.getmtime(LAST_ERROR) >= os.path.getmtime(AGENT):
        return read(LAST_ERROR)
    return None


def last_good():
    """(label, source) of the newest working version: a snapshot, else the git copy."""
    snaps = snapshots()
    if snaps:
        name = os.path.basename(snaps[-1])
        return f"working copy from {name[6:14]} {name[15:17]}:{name[17:19]}", read(snaps[-1])
    git = subprocess.run(["git", "-C", HOME, "show", "HEAD:agent.py"], capture_output=True, text=True)
    if git.returncode == 0:
        return "original version from git", git.stdout
    return None, None


def ask(prompt):
    try:
        return input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return "q"


def recover():
    err = problem()
    label, good = last_good()
    current = read(AGENT) if os.path.exists(AGENT) else ""
    print("\nentrophy recovery\n")
    print("agent.py problem:\n  " + "\n  ".join((err or "none found: it compiles and has not crashed since its last change").strip().splitlines()[-8:]))
    if good is None:
        print("\nNo working copy found (no snapshots and no git history). Nothing to restore.")
        return
    print(f"\nLast working version: {label}")
    if good == current:
        print("agent.py already matches it.")
    while True:
        choice = ask("\n  1) restore it (your current agent.py is backed up first)\n"
                       "  2) repair: run the working version with a minimal prompt to fix agent.py\n"
                       "  3) show what changed\n"
                       "  q) quit without changing anything (also Enter, exit, Ctrl-D)\n> ")
        if choice == "1":
            backup = os.path.join(STATE, time.strftime("broken-%Y%m%d-%H%M%S.py"))
            write(backup, current)
            write(AGENT, good)
            print(f"Restored. Your broken copy is saved at {os.path.relpath(backup, HOME)}.")
            print("Start again with: python3 entrophy.py")
            return
        if choice == "2":
            backup = os.path.join(STATE, time.strftime("broken-%Y%m%d-%H%M%S.py"))
            write(backup, current)
            print(f"Your broken copy is backed up at {os.path.relpath(backup, HOME)}.")
            repair_file = os.path.join(STATE, "repair_agent.py")
            write(repair_file, good)
            run_agent(repair_file, mark_good=lambda: None,
                      repair=err or "agent.py does not behave as the user wants. Ask them what is wrong.")
            print("\nRepair session ended.", "agent.py still has a problem: run --recover again." if problem()
                  else "Start again with: python3 entrophy.py")
            return
        if choice == "3":
            diff = difflib.unified_diff(good.splitlines(), current.splitlines(), "working", "agent.py", lineterm="")
            print("\n".join(diff) or "(no differences)")
        elif choice in ("q", "quit", "exit", "/exit", "/quit", ""):
            print("No changes made.")
            return
        else:
            print(f"Unknown choice {choice!r}. Type 1, 2, 3 or q.")


if __name__ == "__main__":
    load_dotenv()
    use_venv()
    if "--recover" in sys.argv:
        recover()
    else:
        run_agent(AGENT)
