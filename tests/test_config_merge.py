"""Exercise versioned reader-config migration behavior."""

from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from merge_config import merge_config  # noqa: E402


class ConfigMergeTests(unittest.TestCase):
    def test_imports_user_values_and_custom_options_without_readding_omissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "existing.cfg"
            baseline = root / "baseline.cfg"
            template = root / "template.cfg"
            output = root / "output.cfg"

            baseline.write_text(
                "# AFC-PN532-UART config-version: 1\n"
                "[afc_pn532]\n"
                "poll_time: 0.1\n"
                "omitted_option: old-default\n"
                "removed_option: old-default\n"
                "[afc_pn532 lane1]\n"
                "rx_gain: 23\n"
            )
            existing.write_text(
                "# User header comment\n"
                "# AFC-PN532-UART config-version: 1\n"
                "[afc_pn532]\n"
                "poll_time: 0.1\n"
                "removed_option: user-value\n"
                "custom_option: keep-me\n"
                "[afc_pn532 lane1]\n"
                "rx_gain: 33\n"
                "[custom_section]\n"
                "value: preserve\n"
            )
            template.write_text(
                "# AFC-PN532-UART config-version: 2\n"
                "[afc_pn532]\n"
                "poll_time: 0.2\n"
                "omitted_option: new-default\n"
                "new_option: new-value\n"
                "[afc_pn532 lane1]\n"
                "rx_gain: 23\n"
                "[afc_pn532 lane2]\n"
                "rx_gain: 23\n"
                "[new_global_section]\n"
                "enabled: True\n"
            )

            merge_config(existing, template, baseline, output)
            merged = output.read_text()
            self.assertIn("config-version: 2", merged)
            self.assertIn("poll_time: 0.2", merged)  # Unchanged old default adopts new default.
            self.assertNotIn("omitted_option:", merged)  # User omission remains intentional.
            self.assertNotIn("removed_option:", merged)  # Removed managed option is dropped.
            self.assertIn("custom_option: keep-me", merged)
            self.assertIn("rx_gain: 33", merged)
            self.assertNotIn("[afc_pn532 lane2]", merged)  # Keep the user's lane count.
            self.assertIn("[custom_section]", merged)
            self.assertIn("[new_global_section]", merged)
            self.assertIn("new_option: new-value", merged)


if __name__ == "__main__":
    unittest.main()
