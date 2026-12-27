"""`aember dev`: the program from the manifest, run through the SDK's loader."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from aember_project import dev, sdk
from aember_project.cli import main
from aember_project.project import Project


class DevTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "aember-container.json").write_text(
            json.dumps(
                {
                    "name": "app",
                    "command": ["/usr/bin/my-app", "--flag"],
                    "env": {"QT_QPA_FONTDIR": "/usr/share/fonts", "N": 3},
                }
            )
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_program_the_command_starts(self):
        bdir = self.root / "build"
        (bdir / "src").mkdir(parents=True)
        (bdir / "src" / "my-app.cpp").write_text("")  # not it: not executable
        exe = bdir / "src" / "my-app"
        exe.write_text("")
        exe.chmod(0o755)
        self.assertEqual(dev.program(self.root, bdir), exe)
        exe.unlink()
        with self.assertRaises(FileNotFoundError):
            dev.program(self.root, bdir)

    def test_no_command_is_an_error(self):
        (self.root / "aember-container.json").write_text('{"name": "app"}')
        with self.assertRaises(ValueError):
            dev.program(self.root, self.root)

    def test_command_and_environment(self):
        os.environ["LD_LIBRARY_PATH"] = "/somewhere"
        try:
            cmd, env = dev.command(self.root, Path("/b/my-app"), ["--offline"], None)
        finally:
            del os.environ["LD_LIBRARY_PATH"]
        sysroot = sdk.sysroot(self.root, dev.DEV_ARCH)
        self.assertEqual(cmd[0], str(sysroot / "lib" / "ld-linux-x86-64.so.2"))
        self.assertEqual(cmd[3:], ["/b/my-app", "--offline"])
        self.assertNotIn("LD_LIBRARY_PATH", env)
        self.assertEqual(env["QT_QPA_FONTDIR"], "/usr/share/fonts")
        self.assertEqual(env["N"], "3")
        self.assertNotIn("vnc", env.get("QT_QPA_PLATFORM", ""))
        _, env = dev.command(self.root, Path("/b/my-app"), [], "800x480")
        self.assertEqual(env["QT_QPA_PLATFORM"], "vnc:size=800x480:port=5900")
        _, env = dev.command(self.root, Path("/b/my-app"), [], "1024x600:5901")
        self.assertEqual(env["QT_QPA_PLATFORM"], "vnc:size=1024x600:port=5901")

    def test_container_paths_point_into_the_sysroot(self):
        sysroot = sdk.sysroot(self.root, dev.DEV_ARCH)
        (sysroot / "usr/lib/plugins").mkdir(parents=True)
        (self.root / "aember-container.json").write_text(
            json.dumps(
                {
                    "name": "app",
                    "command": ["/usr/bin/my-app"],
                    "env": {"QT_PLUGIN_PATH": "/usr/lib/plugins", "X": "/not/there"},
                }
            )
        )
        _, env = dev.command(self.root, Path("/b/my-app"), [], None)
        self.assertEqual(env["QT_PLUGIN_PATH"], str(sysroot / "usr/lib/plugins"))
        self.assertEqual(env["X"], "/not/there")

    def test_cli_passes_the_apps_arguments(self):
        seen = {}
        original = dev.run
        dev.run = lambda project, args, vnc: seen.update(args=args, vnc=vnc)
        try:
            project = Project(name="app", resources_version="0.1.18", root=self.root)
            main(project, ["dev", "--vnc", "800x480", "--", "--offline", "-x"])
        finally:
            dev.run = original
        self.assertEqual(seen, {"args": ["--offline", "-x"], "vnc": "800x480"})


if __name__ == "__main__":
    unittest.main()
