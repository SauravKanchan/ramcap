"""End-to-end tests of the built ./ramcap. They only signal processes they started."""

import os
import pty
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

RAMCAP = str(Path(__file__).resolve().parent.parent / "ramcap")
PY = sys.executable

# hold(MB): use that much memory for real, then wait.
PRELUDE = """
import os, signal, subprocess, sys, time
def hold(mb, seconds=30):
    global block
    block = os.urandom(1 << 20) * mb
    time.sleep(seconds)
def child(code):
    return subprocess.Popen([sys.executable, "-c", f"PRELUDE = {PRELUDE!r}\\n{PRELUDE}{code}"])
"""


def argv(cap, code):
    return [RAMCAP, cap, "--", PY, "-c", f"PRELUDE = {PRELUDE!r}\n{PRELUDE}{code}"]


def run(cap, code, **kwargs):
    return subprocess.run(argv(cap, code), capture_output=True, text=True, timeout=30, **kwargs)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class PassThrough(unittest.TestCase):
    def test_exit_status(self):
        for code in (0, 1, 7, 255):
            with self.subTest(code=code):
                result = run("200MB", f"sys.exit({code})")
                self.assertEqual((result.returncode, result.stderr), (code, ""))

    def test_death_by_signal(self):
        for sig, status in ((signal.SIGKILL, 137), (signal.SIGTERM, 143), (signal.SIGINT, -signal.SIGINT)):
            with self.subTest(sig=sig):
                code = f"signal.signal({int(sig)}, 0) if {int(sig)} != 9 else 0; os.kill(os.getpid(), {int(sig)})"
                self.assertEqual(run("200MB", code).returncode, status)

    def test_streams_and_arguments(self):
        code = "import sys; print(sys.argv[1:]); print(sys.stdin.read(), file=sys.stderr, end='')"
        words = ["--", "-h", "a b", "", "é"]
        result = subprocess.run(
            [RAMCAP, "200MB", PY, "-c", code, *words], input="typed", capture_output=True, text=True, timeout=30
        )
        self.assertEqual((result.stdout, result.stderr), (f"{words}\n", "typed"))

    def test_extra_descriptor(self):
        read, write = os.pipe()
        run("200MB", f"os.write({write}, b'x')", pass_fds=[write])
        self.assertEqual(os.read(read, 1), b"x")
        os.close(read)
        os.close(write)

    def test_ignored_signal_stays_ignored(self):
        code = "print(int(signal.getsignal(signal.SIGHUP)), int(signal.getsignal(signal.SIGTERM)))"
        ignore = lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.assertEqual(run("200MB", code, preexec_fn=ignore).stdout, "1 0\n")

    def test_errors(self):
        cases = [
            ([], 125, "missing SIZE"),
            (["lots", "true"], 125, "invalid size 'lots'"),
            (["200MB"], 125, "missing COMMAND"),
            (["200MB", "--"], 125, "missing COMMAND"),
            (["200MB", "no-such-command"], 127, "no-such-command: No such file"),
            (["200MB", "/etc/hosts"], 126, "/etc/hosts: Permission denied"),
            (["200MB", "echo", b"\xff"], 125, "valid UTF-8"),
        ]
        for args, status, message in cases:
            with self.subTest(args=args):
                result = subprocess.run([RAMCAP, *args], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, status)
                self.assertIn(message, result.stderr)

    def test_help(self):
        for flag in ("-h", "--help"):
            with self.subTest(flag=flag):
                result = subprocess.run([RAMCAP, flag], capture_output=True, text=True, timeout=30)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                lines = result.stdout.splitlines()
                self.assertTrue(lines[0].startswith("Usage: ramcap SIZE"))
                self.assertLess(max(map(len, lines)), 80)
                self.assertLess(len(lines), 24)

    def test_version(self):
        result = subprocess.run([RAMCAP, "--version"], capture_output=True, text=True, timeout=30)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertRegex(result.stdout, r"^ramcap \d+\.\d+\.\d+\n$")

    def test_help_examples(self):
        text = subprocess.run([RAMCAP, "--help"], capture_output=True, text=True, timeout=30).stdout
        examples = [line.split(":", 1)[1] for line in text.splitlines() if line.startswith("  Cap a ")]
        with tempfile.TemporaryDirectory() as folder:
            os.symlink(RAMCAP, f"{folder}/ramcap")
            # Stand-ins that show how they were called.
            for name in ("python3", "make"):
                Path(folder, name).write_text('#!/bin/sh\necho "${0##*/} $*"\n')
                Path(folder, name).chmod(0o755)
            Path(folder, "big.txt").write_text("b\na\nb\n")
            env = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"}
            outputs = []
            for example in examples:
                result = subprocess.run(
                    example, shell=True, cwd=folder, env=env, capture_output=True, text=True, timeout=30
                )
                self.assertEqual((result.returncode, result.stderr), (0, ""), example)
                outputs.append(result.stdout)
            self.assertEqual(outputs, ["python3 script.py\n", "make -j8\n", ""])
            self.assertEqual(Path(folder, "counts.txt").read_text().split(), ["1", "a", "2", "b"])


class Cap(unittest.TestCase):
    def assert_capped(self, result):
        self.assertEqual(result.returncode, 122, result.stderr)
        self.assertRegex(result.stderr, r"ramcap: stopped the command: it was using \d+ MB, over the \d+MB cap\n$")
        for pid in result.stdout.split():
            self.assertFalse(alive(int(pid)), pid)

    def test_under_cap(self):
        result = run("200MB", "child('hold(40, 0.5)').wait(); hold(60, 0.5); print('done')")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "done\n", ""))

    def test_one_process(self):
        bystander = subprocess.Popen(["sleep", "30"])
        try:
            self.assert_capped(run("100MB", "print(os.getpid(), flush=True); hold(150)"))
            self.assertIsNone(bystander.poll())
        finally:
            bystander.kill()
            bystander.wait()

    def test_total_of_children_and_grandchildren(self):
        # 70 MB each: only the total passes the cap.
        code = """
print(os.getpid(), flush=True)
child('''print(os.getpid(), flush=True)
child("print(os.getpid(), flush=True); hold(70)")
hold(70)''')
hold(70)
"""
        result = run("180MB", code)
        self.assertEqual(len(result.stdout.split()), 3)
        self.assert_capped(result)

    def test_grandchild_whose_parent_ended(self):
        code = """
child('''p = child("print(os.getpid(), flush=True); time.sleep(1); hold(150)")
time.sleep(0.5)''').wait()
time.sleep(30)
"""
        self.assert_capped(run("120MB", code))

    def test_new_session(self):
        code = "child('os.setsid(); print(os.getpid(), flush=True); hold(150)'); time.sleep(30)"
        self.assert_capped(run("120MB", code))

    def test_polite_stop_comes_first(self):
        code = """
def tidy(*_):
    print("tidied", file=sys.stderr)
    sys.exit(3)
signal.signal(signal.SIGTERM, tidy)
hold(150)
"""
        start = time.monotonic()
        result = run("100MB", code)
        self.assert_capped(result)
        self.assertIn("tidied", result.stderr)
        self.assertLess(time.monotonic() - start, 2)

    def test_polite_stop_of_a_suspended_process(self):
        code = """
signal.signal(signal.SIGTERM, lambda *_: (print("tidied", file=sys.stderr), sys.exit(3)))
block = os.urandom(1 << 20) * 150
os.kill(os.getpid(), signal.SIGSTOP)
"""
        result = run("100MB", code)
        self.assert_capped(result)
        self.assertIn("tidied", result.stderr)

    def test_polite_stop_ignored(self):
        code = "signal.signal(signal.SIGTERM, signal.SIG_IGN); print(os.getpid(), flush=True); hold(150)"
        start = time.monotonic()
        result = run("100MB", code)
        self.assert_capped(result)
        self.assertGreater(time.monotonic() - start, 2)

    def test_closed_stderr(self):
        read, write = os.pipe()
        os.close(read)
        result = subprocess.run(argv("100MB", "hold(150)"), stderr=write, timeout=30)
        os.close(write)
        self.assertEqual(result.returncode, 122)


    def test_blocked_stderr(self):
        # Nobody reads the full pipe, so ramcap cannot print, but must still stop the command.
        read, write = os.pipe()
        os.set_blocking(write, False)
        with self.assertRaises(BlockingIOError):
            while True:
                os.write(write, b"x")
        os.set_blocking(write, True)
        code = "signal.signal(signal.SIGTERM, signal.SIG_IGN); print(os.getpid(), flush=True); hold(150)"
        proc = subprocess.Popen(argv("100MB", code), stdout=subprocess.PIPE, stderr=write)
        os.close(write)
        pid = int(proc.stdout.readline())
        deadline = time.monotonic() + 5
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(pid))
        while os.read(read, 65536):
            pass
        self.assertEqual(proc.wait(10), 122)
        proc.stdout.close()
        os.close(read)

    def test_time_suspended_does_not_count(self):
        # Ctrl-Z during the grace period, for longer than ramcap keeps trying.
        ignore = "signal.signal(signal.SIGTERM, signal.SIG_IGN); print(os.getpid(), flush=True); hold(60)"
        proc = subprocess.Popen(
            argv("100MB", f"child({ignore!r}); {ignore}"), stdout=subprocess.PIPE, text=True, start_new_session=True
        )
        pids = [int(proc.stdout.readline()) for _ in range(2)]
        time.sleep(1)
        os.killpg(proc.pid, signal.SIGSTOP)
        time.sleep(8)
        os.killpg(proc.pid, signal.SIGCONT)
        self.assertEqual(proc.wait(10), 122)
        self.assertEqual([alive(pid) for pid in pids], [False, False])
        proc.stdout.close()


class Signals(unittest.TestCase):
    def test_passed_on(self):
        # No terminal here, so SIGINT is passed on too.
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGUSR1, signal.SIGUSR2):
            with self.subTest(sig=sig):
                code = f"signal.signal({int(sig)}, lambda *_: sys.exit(9)); print('ready', flush=True); time.sleep(30)"
                proc = subprocess.Popen(argv("200MB", code), stdout=subprocess.PIPE, start_new_session=True)
                proc.stdout.readline()
                proc.send_signal(sig)
                self.assertEqual(proc.wait(10), 9)
                proc.stdout.close()

    def terminal(self, args):
        """Runs `args` on a new terminal. Returns a function that types keys and one that reads up to a word."""
        pid, fd = pty.fork()
        if pid == 0:
            os.execvp(args[0], args)
        self.addCleanup(os.close, fd)
        seen = b""

        def read_to(word):
            nonlocal seen
            while word not in seen:
                if not select.select([fd], [], [], 10)[0]:
                    self.fail(f"{word!r} not in {seen!r} after 10 seconds")
                try:
                    seen += os.read(fd, 1024)
                except OSError:
                    self.fail(f"{word!r} not in {seen!r}")
            before, seen = seen.split(word, 1)
            return before

        return pid, lambda keys: os.write(fd, keys), read_to

    def test_ctrl_c(self):
        code = "print('ready', flush=True); time.sleep(30)"
        pid, type_keys, read_to = self.terminal(argv("200MB", f"signal.signal(2, 0); {code}"))
        read_to(b"ready")
        type_keys(b"\x03")
        self.assertEqual(os.WTERMSIG(os.waitpid(pid, 0)[1]), signal.SIGINT)

    def test_ctrl_c_handled_by_command(self):
        code = """
hits = []
signal.signal(signal.SIGINT, lambda *_: hits.append(1))
print("ready", flush=True)
end = time.monotonic() + 1
while time.monotonic() < end: time.sleep(0.1)
print("hits", len(hits), flush=True)
input()
sys.exit(4)
"""
        pid, type_keys, read_to = self.terminal(argv("200MB", code))
        read_to(b"ready")
        type_keys(b"\x03")
        read_to(b"hits 1")
        type_keys(b"\n")
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 4)

    def shell_job(self, args):
        """Like `terminal`, but does what a shell does: runs the job in the foreground, and resumes it if it stops."""
        shell = """
import os, signal, sys
pid = os.fork()
if pid == 0:
    os.setpgid(0, 0)
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    os.tcsetpgrp(0, os.getpid())
    signal.signal(signal.SIGTTOU, signal.SIG_DFL)
    os.execv(sys.argv[1], sys.argv[1:])
status = os.waitpid(pid, os.WUNTRACED)[1]
if os.WIFSTOPPED(status):
    print("job stopped", flush=True)
    os.killpg(pid, signal.SIGCONT)
    status = os.waitpid(pid, 0)[1]
sys.exit(os.waitstatus_to_exitcode(status))
"""
        return self.terminal([PY, "-c", shell, *args])

    def check_suspend(self, code, key):
        pid, type_keys, read_to = self.shell_job(argv("200MB", code))
        read_to(b"ready")
        type_keys(key)
        read_to(b"job stopped")
        type_keys(b"\n")
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 6)

    def test_ctrl_z(self):
        self.check_suspend("print('ready', flush=True); input(); sys.exit(6)", b"\x1a")

    def test_command_suspends_only_itself(self):
        self.check_suspend("print('ready', flush=True); os.kill(os.getpid(), signal.SIGTSTP); input(); sys.exit(6)", b"")

    def test_ctrl_z_ignored_by_command(self):
        # The command runs on, so the cap must too.
        code = "signal.signal(signal.SIGTSTP, signal.SIG_IGN); print('ready', flush=True); time.sleep(0.5); hold(150)"
        pid, type_keys, read_to = self.shell_job(argv("100MB", code))
        read_to(b"ready")
        type_keys(b"\x1a")
        self.assertNotIn(b"job stopped", read_to(b"over the 100MB cap"))
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 122)

    def test_command_stopped_and_resumed_by_another_program(self):
        code = "print(f'pid={os.getpid()}.', flush=True); time.sleep(1); hold(150)"
        pid, _, read_to = self.terminal(argv("100MB", code))
        read_to(b"pid=")
        command = int(read_to(b"."))
        os.kill(command, signal.SIGSTOP)
        time.sleep(0.5)
        os.kill(command, signal.SIGCONT)
        read_to(b"over the 100MB cap")
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 122)


# A shell starts background jobs with SIGINT ignored, and every process started here would inherit that.
signal.signal(signal.SIGINT, signal.default_int_handler)

if __name__ == "__main__":
    unittest.main()
