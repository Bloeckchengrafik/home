"""Interactive, one-time user actions offered after installation."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from model import Error, ordered


def available_actions(state, modules, requested, desired):
    decisions = state.get("actions", {})
    eligible = []
    for key in ordered(requested, lambda key: desired[key]["deps"]):
        if key not in modules:
            continue
        for name, (label, script) in modules[key].actions.items():
            identifier = f"{key}/{name}"
            if identifier not in decisions:
                eligible.append((identifier, label, script))
    return eligible


def offer_actions(state, home, actions):
    if not actions or not sys.stdin.isatty():
        return
    print("Optional actions: y = run now, ~ = defer, n = never offer again.")
    for identifier, label, script in actions:
        while True:
            try:
                choice = input(f"{identifier} — {label} [y/~/n] ").strip().lower()
            except EOFError:
                return
            if choice in ("y", "~", "n", ""):
                break
        if choice == "y":
            try:
                with tempfile.TemporaryDirectory(dir=state.path) as directory:
                    executable = Path(directory) / identifier.rsplit("/", 1)[1]
                    executable.write_bytes(script)
                    executable.chmod(0o700)
                    subprocess.run([str(executable)], cwd=home, env=dict(os.environ, HOME=str(home)), check=True)
            except (OSError, subprocess.CalledProcessError) as exc:
                raise Error(f"Action {identifier} failed and can be retried on a later install. "
                            "The deployment is already in place.") from exc
        if choice in ("y", "n"):
            state.data.setdefault("actions", {})[identifier] = "completed" if choice == "y" else "never"
            state.save()
