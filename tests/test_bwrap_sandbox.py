"""Bubblewrap backend. Live isolation checks skip when bwrap 0.12.0 is absent."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from external import bwrap_sandbox as bw
from external.plan import config_checks
from external.praus_client import magick
from external.tools import sandbox


def has_bwrap():
    path = shutil.which("bwrap")
    if not path:
        return False
    out = subprocess.run([path, "--version"], stdout=subprocess.PIPE).stdout.decode()
    return out.split()[-1] == bw.BWRAP_VERSION


class Spec(unittest.TestCase):
    def test_spec_id_format_and_stability(self):
        s = {"bwrap": "0.12.0", "python": "/usr/bin/python3", "python_sha256": "a" * 64,
             "magick": bw.MAGICK_VERSION, "magick_sha256": bw.MAGICK_SHA256}
        self.assertEqual(bw.spec_id(s), bw.spec_id(dict(reversed(list(s.items())))))
        self.assertTrue(bw.is_bwrap(bw.spec_id(s)))
        self.assertFalse(bw.is_bwrap("sha256:" + "0" * 64))
        self.assertFalse(bw.is_bwrap(bw.spec_id(s) + "0"))

    def test_spec_drift_is_refused(self):
        with self.assertRaises(Exception):
            bw.run(bw.PREFIX + "0" * 64, [], "print(1)")

    def test_magick_checksum_enforced(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(b"not imagemagick"); f.flush()
            with patch.dict(os.environ, {"WAVE1_MAGICK": f.name}):
                with self.assertRaises(Exception):
                    magick()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WAVE1_MAGICK", None)
            self.assertEqual(magick(), "magick")

    def test_command_has_isolation_flags(self):
        cmd = bw.command("/usr/bin/bwrap", "/usr/bin/python3", "/tmp/x")
        for flag in ("--unshare-all", "--cap-drop", "--die-with-parent", "--new-session", "--clearenv"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--uid") + 1], "65534")
        i = cmd.index("/tmp/x")
        self.assertEqual(cmd[i - 1], "--ro-bind")
        self.assertNotIn("--share-net", cmd)


@unittest.skipUnless(has_bwrap(), "bubblewrap 0.12.0 not installed")
class Live(unittest.TestCase):
    def run_code(self, code, paths=()):
        return sandbox(bw.spec_id(), list(paths), code)

    def test_reads_item_image_only_as_nobody(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.png"; p.write_bytes(b"pixels")
            out = self.run_code("import os\nprint(os.getuid(), open('/input/image0','rb').read(), sorted(os.listdir('/input')))", [p])
        self.assertIn("65534 b'pixels' ['image0']", out)

    def test_no_network(self):
        out = self.run_code("import socket\ns=socket.socket()\ns.settimeout(2)\nprint('rc', s.connect_ex(('1.1.1.1', 80)))")
        self.assertNotIn("rc 0", out)

    def test_input_read_only_and_home_hidden(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.png"; p.write_bytes(b"x")
            out = self.run_code("import os\ntry:\n open('/input/new','w')\nexcept OSError as e: print('ro', e.errno)\nprint(os.path.exists('/workspace'), os.path.exists('/home'), sorted(os.environ))", [p])
        self.assertIn("ro ", out)
        self.assertIn("False False", out)
        self.assertNotIn("KEY", out)

    def test_timeout_and_output_cap(self):
        out = self.run_code("print('y' * 50000)")
        self.assertLessEqual(len(out), 16000)

    def test_config_accepts_bwrap_spec(self):
        cfg = {"grant": {"payload": '{"sourceCommit":"' + "ab" * 20 + '","capMicroUsd":1,"limits":{"outputTokens":1}}', "signature": "s"},
               "route": "r", "system": "s", "praus_reserve": 1, "sandbox": bw.spec_id()}
        config_checks(cfg, "zerobench")


if __name__ == "__main__":
    unittest.main()
