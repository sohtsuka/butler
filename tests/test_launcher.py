"""The launcher finds its task CLI however it was invoked, and rotates its session on request."""

import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from butler import launcher  # noqa: E402


class TaskExeTests(unittest.TestCase):
    def test_relative_launcher_finds_its_sibling_after_chdir(self):
        """`bin/butler` from a checkout chdirs to BUTLER_HOME before it looks up butler-task."""
        with tempfile.TemporaryDirectory() as home:
            code = ("import os, runpy, sys; sys.argv = ['bin/butler'];"
                    "sys.path.insert(0, 'src'); from butler import launcher;"
                    f"os.chdir({home!r}); print(launcher.task_exe())")
            env = {**os.environ, "BUTLER_HOME": home, "PATH": "/usr/bin:/bin"}
            out = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                                 capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(out, str(REPO / "bin" / "butler-task"))


class NewSessionTests(unittest.TestCase):
    OLD = "11111111-1111-4111-8111-111111111111"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, value in (("STATE_HOME", self.home),
                            ("ID_FILE", self.home / "butler-session-id"),
                            ("OLD_ID_FILE", self.home / "butler-session-id.old")):
            self.enterContext(patch.object(launcher, name, value))
        self.enterContext(patch.object(launcher.subprocess, "run", side_effect=AssertionError(
            "unexpected subprocess; real herdr must never run in these tests")))
        # Where start() would launch claude: record the argv it would use instead.
        self.launched = []
        self.enterContext(patch.object(launcher, "own_pane", return_value=None))
        self.enterContext(patch.object(launcher, "start_in_new_tab",
                                       side_effect=lambda: self.launched.append(launcher.claude_args())))
        self.out = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def herdr(self, running: bool):
        found = (0, {"result": {"agent": {"pane_id": "w1:p1", "tab_id": "w1:t1"}}}) if running \
            else (1, {"error": {"code": "agent_not_found", "message": "no such agent"}})
        return patch.object(launcher, "herdr", return_value=found)

    def pin(self, sid: str) -> None:
        launcher.ID_FILE.write_text(f"{sid}\n")

    def test_rotates_and_starts_a_fresh_session(self):
        self.pin(self.OLD)
        with self.herdr(running=False):
            launcher.start(new_session=True)
        new = launcher.ID_FILE.read_text().strip()
        self.assertNotEqual(new, self.OLD)
        self.assertEqual(launcher.OLD_ID_FILE.read_text().strip(), self.OLD)
        self.assertEqual(self.launched[0][:2], ["--session-id", new])
        self.assertIn(f"claude --resume {self.OLD}", self.out.getvalue())
        self.assertEqual(sorted(p.name for p in self.home.iterdir()),
                         ["butler-session-id", "butler-session-id.old"])  # no stray tmp files

    def test_second_rotation_keeps_only_the_latest_old_id(self):
        self.pin(self.OLD)
        with self.herdr(running=False):
            launcher.start(new_session=True)
            middle = launcher.ID_FILE.read_text().strip()
            launcher.start(new_session=True)
        self.assertEqual(launcher.OLD_ID_FILE.read_text().strip(), middle)

    def test_without_a_pinned_id_just_starts_fresh(self):
        with self.herdr(running=False):
            launcher.start(new_session=True)
        self.assertFalse(launcher.OLD_ID_FILE.exists())
        self.assertEqual(self.launched[0][:2], ["--session-id", launcher.ID_FILE.read_text().strip()])

    def test_refuses_while_the_butler_runs(self):
        self.pin(self.OLD)
        with self.herdr(running=True), self.assertRaises(SystemExit) as raised:
            launcher.start(new_session=True)
        self.assertIn("exit it first", str(raised.exception.code))
        self.assertEqual(launcher.ID_FILE.read_text().strip(), self.OLD)
        self.assertFalse(launcher.OLD_ID_FILE.exists())
        self.assertEqual(self.launched, [])

    def test_plain_start_keeps_the_pinned_id(self):
        self.pin(self.OLD)
        with self.herdr(running=False):
            launcher.start()
        self.assertEqual(launcher.ID_FILE.read_text().strip(), self.OLD)
        self.assertFalse(launcher.OLD_ID_FILE.exists())


class HelpTests(unittest.TestCase):
    def test_new_session_flag_in_help(self):
        out = subprocess.run([sys.executable, str(REPO / "bin" / "butler"), "--help"],
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("--new-session", out)


if __name__ == "__main__":
    unittest.main()
