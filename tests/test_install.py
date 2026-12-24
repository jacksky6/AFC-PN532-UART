"""Exercise the real installer in isolated Linux directories and Git clones."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import venv


ROOT = Path(__file__).resolve().parents[1]
VERSION_HEADER = next(
    line for line in (ROOT / "config/afc_pn532.cfg").read_text(encoding="utf-8").splitlines()
    if line.startswith("# AFC-PN532-UART config-version:"))
CONFIG_VERSION = int(VERSION_HEADER.rsplit(":", 1)[1])


@unittest.skipUnless(sys.platform.startswith("linux"), "Requires Linux shell and symlinks")
class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = dict(os.environ, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=os.devnull)
        self.env.pop("KLIPPER_DIR", None)
        self.env.pop("KLIPPER_VENV", None)
        self.repo = self.home / "plugin checkout"
        self.source = self.repo / "klippy/extras"
        (self.source / "afc_pn532_impl").mkdir(parents=True)
        (self.source / "afc_pn532_impl/__init__.py").touch()
        (self.source / "afc_pn532.py").touch()
        (self.repo / "config").mkdir()
        (self.repo / "config/afc_pn532.cfg").write_bytes(
            (ROOT / "config/afc_pn532.cfg").read_bytes())
        (self.repo / "config/history").mkdir(parents=True)
        for baseline in (ROOT / "config/history").glob("*.cfg"):
            (self.repo / "config/history" / baseline.name).write_bytes(baseline.read_bytes())
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts/merge_config.py").write_bytes(
            (ROOT / "scripts/merge_config.py").read_bytes())
        for script in ("install.sh", "uninstall.sh"):
            (self.repo / script).write_bytes((ROOT / script).read_bytes())

        self.printer_config = self.home / "printer_data/config"
        self.printer_config.mkdir(parents=True)
        self.afc_config = self.printer_config / "afc_pn532.cfg"

        self.klipper = self.home / "klipper"
        self.extras = self.klipper / "klippy/extras"
        self.extras.mkdir(parents=True)
        (self.klipper / "klippy/klippy.py").touch()
        self.afc = self.home / "custom AFC"
        (self.afc / "extras").mkdir(parents=True)
        (self.afc / "extras/AFC.py").touch()
        (self.extras / "AFC.py").symlink_to(self.afc / "extras/AFC.py")

    def install(self, answer="y\ny\n", *args):
        return subprocess.run(["sh", self.repo / "install.sh", *args], cwd=self.home,
                              env=self.env, input=answer, text=True, capture_output=True,
                              timeout=10)

    def klipper_env(self, path=None):
        # A real isolated interpreter with a local pip stand-in. No downloads.
        path = path or self.home / "klippy-env"
        venv.EnvBuilder(with_pip=False, symlinks=True).create(path)
        lib = next((path / "lib").glob("python*/site-packages"))
        self.pip_log = lib / "packages.log"
        (lib / "pip.py").write_text("""
import os
from pathlib import Path
import sys
root = Path(__file__).parent
package = sys.argv[-1]
with (root / "packages.log").open("a") as log:
    print(package, file=log)
if os.environ.get("FAIL_INSTALL") == package:
    sys.exit(1)
if package == "cbor2":
    (root / "cbor2.py").write_text("CBORDecoder = object")
elif package == "pycryptodome":
    for subdir, module, symbol in [("Protocol", "KDF", "HKDF"),
                                   ("Hash", "SHA256", "SHA256"),
                                   ("Cipher", "AES", "AES")]:
        target = root / "Crypto" / subdir
        target.mkdir(parents=True, exist_ok=True)
        (target / (module + ".py")).write_text(symbol + " = object")
else:
    sys.exit(2)
""")
        return lib

    def test_optional_packages_require_consent_and_can_be_added_later(self):
        lib = self.klipper_env()
        result = self.install("y\n\n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Install pycryptodome", result.stdout)
        self.assertIn("Install cbor2", result.stdout)
        self.assertFalse(self.pip_log.exists())
        self.assertTrue(self.afc_config.exists())
        result = self.install("y\nn\n")
        self.assertEqual(self.pip_log.read_text().splitlines(), ["pycryptodome"])
        self.assertIn("Restart Klipper manually", result.stdout)
        (lib / "Crypto").rename(lib / "Cryptodome")
        result = self.install("yes\n")
        self.assertIn("pycryptodome support available", result.stdout)
        self.assertNotIn("Install pycryptodome", result.stdout)
        self.assertEqual(self.pip_log.read_text().splitlines(), ["pycryptodome", "cbor2"])
        result = self.install("")
        self.assertNotIn("[y/N]", result.stdout)
        self.assertNotIn("Restart Klipper manually", result.stdout)

    def test_optional_install_failure_does_not_block_the_other_package(self):
        path = self.home / "custom klipper env"
        self.klipper_env(path)
        self.env.update(KLIPPER_VENV=str(path), FAIL_INSTALL="pycryptodome")
        result = self.install("y\ny\ny\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Could not install pycryptodome", result.stdout)
        self.assertIn("cbor2 installed", result.stdout)
        self.assertTrue(self.afc_config.exists())
        result = self.install("")
        self.assertIn("Install pycryptodome", result.stdout)
        self.assertNotIn("Install cbor2", result.stdout)

    def test_cancel_or_invalid_venv_never_installs_optional_packages(self):
        self.klipper_env()
        result = self.install("n\ny\ny\n")
        self.assertNotIn("Install pycryptodome", result.stdout)
        self.assertFalse(self.pip_log.exists())
        self.env["KLIPPER_VENV"] = sys.base_prefix
        result = self.install("y\ny\ny\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Skipping optional packages", result.stdout)
        self.assertNotIn("Install pycryptodome", result.stdout)
        self.assertFalse(self.pip_log.exists())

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

    def test_confirmation_displays_paths_and_only_requests_manual_restart(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.klipper), result.stdout)
        self.assertIn(str(self.afc), result.stdout)
        self.assertIn(str(self.afc_config), result.stdout)
        self.assertIn("Install AFC-PN532-UART now? [y/N]", result.stdout)
        self.assertNotIn("Copy the default four-lane configuration", result.stdout)
        self.assertEqual(result.stdout.count("?"), 1)
        self.assertIn("[include afc_pn532.cfg]", result.stdout)
        self.assertIn("Restart Klipper manually", result.stdout)
        for name in ("afc_pn532.py", "afc_pn532_impl"):
            self.assertEqual((self.extras / name).readlink(), self.source / name)
        self.assertTrue(self.afc_config.is_file())
        config_text = self.afc_config.read_text()
        for lane, channel in (("lane1", 0), ("lane2", 1), ("lane3", 2), ("lane4", 3)):
            self.assertIn(f"[afc_pn532 {lane}]", config_text)
            self.assertIn(f"uart_channel: {channel}", config_text)
            self.assertIn(f"[AFC_stepper {lane}]", config_text)
            self.assertIn(f"homing_endstop_pins: afc_pn532:{lane}", config_text)
        self.assertIn("[mcu rfid]", config_text)
        self.assertIn("canbus_uuid: <RFID-UART-HUB CAN UUID>", config_text)
        self.assertIn("canbus_interface: can0", config_text)
        self.assertIn("scan_distance: 700", config_text)
        self.assertEqual(config_text.count("\nload_to_hub: False\n"), 4)
        self.assertIn(
            "#serial: /dev/serial/by-id/<RFID-UART-HUB USB serial>", config_text)

    def test_missing_config_with_current_links_requires_confirmation(self):
        for name in ("afc_pn532.py", "afc_pn532_impl"):
            (self.extras / name).symlink_to(self.source / name)

        result = self.install("n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Install AFC-PN532-UART now? [y/N]", result.stdout)
        self.assertIn("setup was cancelled", result.stdout)
        self.assertFalse(self.afc_config.exists())

        result = self.install("y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.afc_config.is_file())

    def test_existing_config_is_preserved_on_reinstall(self):
        self.afc_config.parent.mkdir(parents=True, exist_ok=True)
        current = VERSION_HEADER + "\n# User configuration\ncustom: value\n"
        self.afc_config.write_text(current)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Reader configuration is current", result.stdout)
        self.assertEqual(self.afc_config.read_text(), current)

    def test_current_install_is_quiet_and_does_not_repeat_setup_instructions(self):
        self.afc_config.parent.mkdir(parents=True, exist_ok=True)
        self.afc_config.write_text(VERSION_HEADER + "\n")
        for name in ("afc_pn532.py", "afc_pn532_impl"):
            (self.extras / name).symlink_to(self.source / name)
        result = self.install("")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Install AFC-PN532-UART now?", result.stdout)
        self.assertIn("Status", result.stdout)
        self.assertNotIn("\nInstall\n", result.stdout)
        self.assertNotIn("Applying changes", result.stdout)
        self.assertIn("already up to date", result.stdout)
        self.assertNotIn("Restart Klipper manually", result.stdout)

    def test_unversioned_config_is_preserved_without_history_baseline(self):
        self.afc_config.parent.mkdir(parents=True, exist_ok=True)
        original = (
            "# User preamble\n"
            "[afc_pn532]\n"
            "probe_poll_interval: 0.05\n"
            "spoolman_lookup: False\n"
            "custom_reader_option: keep-me\n"
        )
        self.afc_config.write_text(original)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No migration baseline for the existing reader config", result.stdout)
        self.assertEqual(self.afc_config.read_text(), original)
        self.assertEqual(list(self.afc_config.parent.glob("afc_pn532.cfg.backup.*")), [])

    def test_older_config_is_preserved_without_history_baseline(self):
        self.afc_config.parent.mkdir(parents=True, exist_ok=True)
        original = "# AFC-PN532-UART config-version: 2\n[afc_pn532]\nrx_gain: 23\n"
        self.afc_config.write_text(original)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No migration baseline for reader config version 2", result.stdout)
        self.assertEqual(self.afc_config.read_text(), original)

    def test_newer_config_is_preserved_without_upgrade_prompt(self):
        self.afc_config.parent.mkdir(parents=True, exist_ok=True)
        newer = (f"# AFC-PN532-UART config-version: {CONFIG_VERSION + 1}\n"
                 "# Keep newer settings\n")
        self.afc_config.write_text(newer)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("is newer than this installer", result.stdout)
        self.assertNotIn("Upgrade reader configuration", result.stdout)
        self.assertEqual(self.afc_config.read_text(), newer)

    def test_cancel_does_not_create_config(self):
        result = self.install("n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.afc_config.exists())

    def test_missing_klipper_prompts_for_custom_path(self):
        custom = self.home / "other klipper"
        self.klipper.rename(custom)
        result = self.install(f"{custom}\ny\ny\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((custom / "klippy/extras/afc_pn532.py").is_symlink())

    def test_incomplete_klipper_and_broken_afc_stop_installation(self):
        entry = self.klipper / "klippy/klippy.py"
        entry.unlink()
        self.assertNotEqual(self.install("\n").returncode, 0)
        entry.touch()
        (self.afc / "extras/AFC.py").unlink()
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AFC.py", result.stderr)
        self.assertNotIn("[y/N]", result.stdout)
        self.assertFalse((self.extras / "afc_pn532.py").is_symlink())

    def test_reinstall_replaces_old_and_broken_links_only_after_confirmation(self):
        old = self.home / "old plugin"
        old.mkdir()
        (old / "afc_pn532_impl").mkdir()
        for name in ("afc_pn532.py", "afc_pn532_impl"):
            (self.extras / name).symlink_to(old / name)
        for answer in ("", "\n", "n\n"):
            self.install(answer)
            for name in ("afc_pn532.py", "afc_pn532_impl"):
                self.assertEqual((self.extras / name).readlink(), old / name)
        result = self.install("Y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Upgrade AFC-PN532-UART now? [y/N]", result.stdout)
        self.assertEqual(self.install().returncode, 0)
        for name in ("afc_pn532.py", "afc_pn532_impl"):
            self.assertEqual((self.extras / name).readlink(), self.source / name)
        self.assertEqual(list((old / "afc_pn532_impl").iterdir()), [])
        self.assertEqual(list((self.source / "afc_pn532_impl").iterdir()),
                         [self.source / "afc_pn532_impl/__init__.py"])

    def test_real_directory_conflict_leaves_first_link_intact(self):
        original = self.extras / "afc_pn532.py"
        original.symlink_to(self.home / "previous")
        (self.extras / "afc_pn532_impl").mkdir()
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("afc_pn532_impl", result.stderr)
        self.assertEqual(original.readlink(), self.home / "previous")
