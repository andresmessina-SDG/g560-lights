import os
import tempfile
import unittest
from unittest import mock

from g560_lights import autostart


class AutostartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.saved = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self.tmp  # never touch the real login items
        patched = mock.patch.object(autostart, "launcher", lambda: "/bin/true")  # as if installed
        patched.start()
        self.addCleanup(patched.stop)

    def tearDown(self):
        if self.saved is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self.saved

    def test_path_follows_xdg_config_home(self):
        self.assertEqual(autostart.path(), os.path.join(self.tmp, "systemd", "user", "g560-hub.service"))

    def test_off_by_default(self):
        self.assertFalse(autostart.is_enabled())

    def test_turning_on_writes_and_enables_a_hidden_launch_service(self):
        autostart.set_enabled(True)
        self.assertTrue(autostart.is_enabled())
        text = open(autostart.path()).read()
        self.assertIn("ExecStart=%h/.local/bin/g560-lights --background", text)
        self.assertIn("KillMode=process", text)
        link = os.path.join(self.tmp, "systemd", "user", "graphical-session.target.wants", "g560-hub.service")
        self.assertEqual(os.readlink(link), autostart.path())

    def test_turning_off_removes_it_and_is_safe_to_repeat(self):
        autostart.set_enabled(True)
        autostart.set_enabled(False)
        self.assertFalse(autostart.is_enabled())
        autostart.set_enabled(False)  # already off: no error

    def test_cannot_be_enabled_before_the_launcher_is_installed(self):
        with mock.patch.object(autostart, "launcher", lambda: os.path.join(self.tmp, "missing")):
            with self.assertRaisesRegex(OSError, "install.sh"):
                autostart.set_enabled(True)
        self.assertFalse(autostart.is_enabled())

    def test_unwritable_folder_raises_oserror(self):
        os.environ["XDG_CONFIG_HOME"] = "/proc/nonexistent-dir"
        with self.assertRaises(OSError):
            autostart.set_enabled(True)


if __name__ == "__main__":
    unittest.main()
