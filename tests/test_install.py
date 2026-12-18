"""Exercise the real installer in isolated Linux directories and Git clones."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform.startswith("linux"), "Requires Linux shell and symlinks")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = dict(os.environ, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=os.devnull)
        self.env.pop("KLIPPER_DIR", None)
        self.repo = self.home / "plugin checkout"
        self.source = self.repo / "klippy/extras"
        (self.source / "afc_pn532_impl").mkdir(parents=True)
        (self.source / "afc_pn532_impl/__init__.py").touch()
        (self.source / "afc_pn532.py").touch()
        for script in ("install.sh", "uninstall.sh"):
            (self.repo / script).write_bytes((ROOT / script).read_bytes())

        self.klipper = self.home / "klipper"
        self.extras = self.klipper / "klippy/extras"
        self.extras.mkdir(parents=True)
        (self.klipper / "klippy/klippy.py").touch()
        self.afc = self.home / "custom AFC"
        (self.afc / "extras").mkdir(parents=True)
        (self.afc / "extras/AFC.py").touch()
        (self.extras / "AFC.py").symlink_to(self.afc / "extras/AFC.py")

    def install(self, answer="y\n", *args):
        return subprocess.run(["sh", self.repo / "install.sh", *args], cwd=self.home,
                              env=self.env, input=answer, text=True, capture_output=True,
                              timeout=10)

    def git(self, directory, *args):
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                               *args], cwd=directory, env=self.env, text=True,
                              capture_output=True, check=True).stdout.strip()

    def prepare_update(self):
        upstream = self.home / "fork"
        self.repo.rename(upstream)
        self.git(upstream, "init", "-b", "dev")
        self.git(upstream, "add", ".")
        self.git(upstream, "commit", "-m", "Initial installer")
        self.git(self.home, "clone", "-o", "fork", str(upstream), str(self.repo))
        self.git(self.repo, "branch", "-m", "local")
        script = upstream / "install.sh"
        script.write_text(script.read_text() + '\necho "Updated script ran"\n')
        self.git(upstream, "commit", "-am", "Update installer")
        return self.git(upstream, "rev-parse", "HEAD")

    def test_update_reexecutes_once_from_renamed_tracking_branch(self):
        latest = self.prepare_update()
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), latest)
        self.assertEqual(result.stdout.count("Updated script ran"), 1)
        self.assertEqual(result.stdout.count("Checking for updates"), 1)
        self.assertEqual(self.git(self.repo, "branch", "--show-current"), "local")

    def test_update_preserves_local_edits_and_allows_explicit_skip(self):
        self.prepare_update()
        original = self.git(self.repo, "rev-parse", "HEAD")
        (self.source / "afc_pn532.py").write_text("# local changes")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.extras / "afc_pn532.py").is_symlink())
        result = self.install("y\n", "-z")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), original)
        self.assertEqual((self.extras / "afc_pn532.py").read_text(), "# local changes")

    def test_diverged_branch_does_not_merge_or_install(self):
        self.prepare_update()
        self.git(self.repo, "commit", "--allow-empty", "-m", "Local work")
        original = self.git(self.repo, "rev-parse", "HEAD")
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), original)
        self.assertFalse((self.extras / "afc_pn532.py").is_symlink())

    def test_fetch_failure_stops_before_install(self):
        self.prepare_update()
        self.git(self.repo, "remote", "set-url", "fork", str(self.home / "unavailable"))
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("./install.sh -z", result.stderr)
        self.assertFalse((self.extras / "afc_pn532.py").is_symlink())

    def test_ahead_branch_keeps_its_commits(self):
        self.prepare_update()
        self.git(self.repo, "pull", "--ff-only")
        self.git(self.repo, "commit", "--allow-empty", "-m", "Local work")
        original = self.git(self.repo, "rev-parse", "HEAD")
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ahead", result.stdout)
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), original)
