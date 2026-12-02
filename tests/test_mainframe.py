import fcntl
import os
import pty
import re
import runpy
import select
import signal
import struct
import subprocess
import termios
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch


LAUNCHER = Path(__file__).resolve().parents[1] / "modules/mainframe/rootfs/usr/bin/mainframe"
launch = runpy.run_path(str(LAUNCHER))["launch"]


class MainframeLayoutTests(unittest.TestCase):
    def test_isolated_view_uses_model_width_with_or_without_parent_tmux(self):
        for columns, model, width in ((120, 2, 80), (160, 5, 132), (80, 2, 80)):
            for parent in ({}, {"TMUX": "/tmp/parent,123,0", "TMUX_PANE": "%4"}):
                with (self.subTest(columns=columns, model=model, parent=bool(parent)),
                      patch.dict(os.environ, parent, clear=True),
                      patch("sys.stdin.isatty", return_value=True),
                      patch("sys.stdout.isatty", return_value=True),
                      patch("sys.stdout.fileno", return_value=1),
                      patch("os.get_terminal_size", return_value=os.terminal_size((columns, 42))),
                      patch("subprocess.call", return_value=0) as call,
                      patch("subprocess.run") as cleanup):
                    launch("demo", {"model": model, "password_entry": None,
                                    "address": "example.invalid", "port": 23, "tls": False})
                    command = call.call_args.args[0]
                    self.assertEqual(command[command.index("emulator") + 1:][:2], ["-x", str(width)])
                    self.assertEqual(command[-3:], ["attach-session", "-t", "view"])
                    self.assertFalse({"TMUX", "TMUX_PANE"} & call.call_args.kwargs["env"].keys())
                    self.assertEqual(cleanup.call_args.args[0][2], command[2])
                    self.assertEqual(dict(os.environ), parent)

    def test_plain_preserves_parent_terminal(self):
        with patch.dict(os.environ, {"TMUX": "parent"}), patch("subprocess.call", return_value=0) as call:
            launch("demo", {"model": 2, "password_entry": None,
                            "address": "example.invalid", "port": 23, "tls": False}, plain=True)
            self.assertEqual(call.call_args.args[0][0], "c3270")
            self.assertEqual(call.call_args.kwargs["env"]["TMUX"], "parent")


    @unittest.skipUnless(os.environ.get("HOME_TEST_TMUX"), "requires a local tmux socket")
    def test_resize_keeps_the_same_emulator_process(self):
        launcher_globals = launch.__globals__
        config = LAUNCHER.parents[1] / "share/mainframe/tmux.conf"
        identifier = uuid.uuid4()
        pid, terminal = pty.fork()

        def resize(fd, columns):
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 42, columns, 0, 0))

        if pid == 0:
            try:
                resize(0, 120)
                os.environ["TERM"] = "xterm-256color"
                with (patch.dict(launcher_globals, {"TMUX_CONFIG": str(config)}),
                      patch.object(uuid, "uuid4", return_value=identifier)):
                    launcher_globals["emulator_command"] = lambda *_: [
                        "/bin/sh", "-c", "stty -echo; echo APP-PID=$$; read -r line; test \"$line\" = quit",
                    ]
                    os._exit(launch("demo", {"model": 2, "password_entry": None}))
            finally:
                os._exit(1)

        def capture_until(*markers):
            data = b""
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not all(re.search(m, data) for m in markers):
                if select.select([terminal], [], [], 0.1)[0]:
                    try:
                        chunk = os.read(terminal, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    data += chunk
            for marker in markers:
                self.assertTrue(re.search(marker, data), f"Missing {marker!r} in {data[-2000:]!r}")
            return data

        reaped = False
        try:
            app_pid = rb"APP-PID=([0-9]+)"
            initial = capture_until(rb";21H", app_pid)
            process = re.search(app_pid, initial)[1]
            resize(terminal, 160)
            capture_until(rb";41H", b"APP-PID=" + process)
            resize(terminal, 65)
            capture_until(b"APP-PID=" + process)
            resize(terminal, 100)
            capture_until(rb";11H", b"APP-PID=" + process)
            os.write(terminal, b"quit\r")
            capture_until(rb"\[exited\]")
            _, status = os.waitpid(pid, 0)
            reaped = True
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        finally:
            os.close(terminal)
            if not reaped:
                subprocess.run(["tmux", "-L", f"mainframe-{identifier.hex}", "kill-server"],
                               capture_output=True)
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
