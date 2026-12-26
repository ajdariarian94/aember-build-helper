import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from aember.manifest import parse
from aember.rootfs import (
    _norm,
    build_squashfs,
    list_squashfs,
    write_stream,
)

from .helpers import needs_squashfs


def project(t: Path) -> Path:
    stage = t / "stage"
    (stage / "usr" / "bin").mkdir(parents=True)
    (stage / "usr" / "bin" / "app").write_text("#!/bin/sh\necho base\n")
    os.chmod(stage / "usr" / "bin" / "app", 0o755)
    (stage / "etc").mkdir()
    (stage / "etc" / "app.conf").write_text("x=1\n")
    os.symlink("app", stage / "usr" / "bin" / "app-link")
    (t / "override").write_text("#!/bin/sh\necho override\n")
    (t / "data.txt").write_text("data\n")
    return stage


def manifest(t: Path):
    project(t)
    return parse(
        {
            "name": "app",
            "rootfs": {"dir": "stage"},
            "command": ["/usr/bin/app"],
            "files": [
                {"src": "override", "dst": "/usr/bin/app", "mode": "0755"},
                {"src": "data.txt", "dst": "/opt/app/share/data.txt"},
            ],
        },
        t,
    )


class StreamTest(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(_norm("./usr/bin/"), "usr/bin")
        self.assertEqual(_norm("/.hidden"), ".hidden")
        self.assertEqual(_norm("."), "")
        self.assertEqual(_norm("./"), "")

    def test_dir_rootfs_with_files_mount_points_and_root_owner(self):
        with tempfile.TemporaryDirectory() as t:
            buf = io.BytesIO()
            write_stream(manifest(Path(t)), buf)
            buf.seek(0)
            with tarfile.open(fileobj=buf) as tar:
                members = {m.name: m for m in tar.getmembers()}
                names = list(members)
                # replaced, not duplicated
                self.assertEqual(names.count("usr/bin/app"), 1)
                self.assertIn(b"override", tar.extractfile("usr/bin/app").read())
                self.assertEqual(members["usr/bin/app"].mode, 0o755)
                self.assertTrue(members["usr/bin/app-link"].issym())
                # parents of added files
                for d in ("opt", "opt/app", "opt/app/share"):
                    self.assertTrue(members[d].isdir(), d)
                # what aember mounts over
                for d in ("proc", "sys", "dev", "tmp", "run", "host-logs"):
                    self.assertTrue(members[d].isdir(), d)
                self.assertEqual(members["tmp"].mode, 0o1777)
                self.assertTrue(
                    all(m.uid == 0 and m.gid == 0 for m in members.values())
                )

    def test_notices_for_what_the_image_carries(self):
        import gzip

        with tempfile.TemporaryDirectory() as t:
            m = manifest(Path(t))
            # Nothing third-party: no notices.
            buf = io.BytesIO()
            write_stream(m, buf)
            buf.seek(0)
            with tarfile.open(fileobj=buf) as tar:
                self.assertNotIn("usr/share/licenses/app/NOTICES.gz", tar.getnames())
            # A C library and Qt in the image, Monocypher compiled in.
            stage = Path(t) / "stage"
            (stage / "lib").mkdir()
            (stage / "lib" / "libc.so.6").write_bytes(b"x")
            (stage / "usr" / "lib").mkdir()
            (stage / "usr" / "lib" / "libQt6Core.so.6").write_bytes(b"x")
            m.notices = ["monocypher"]
            buf = io.BytesIO()
            write_stream(m, buf)
            buf.seek(0)
            with tarfile.open(fileobj=buf) as tar:
                text = gzip.decompress(
                    tar.extractfile("usr/share/licenses/app/NOTICES.gz").read()
                ).decode()
        self.assertIn("GNU C Library", text)
        self.assertIn("Qt 6", text)
        self.assertIn("Monocypher", text)
        self.assertIn("=== LGPL-3.0-only ===", text)
        self.assertNotIn("OpenSSL", text)

    def test_unknown_notices_are_an_error(self):
        with tempfile.TemporaryDirectory() as t:
            m = manifest(Path(t))
            m.notices = ["no-such-library"]
            with self.assertRaises(RuntimeError):
                write_stream(m, io.BytesIO())

    @needs_squashfs
    def test_squashfs_image(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "out" / "app.squashfs"
            build_squashfs(manifest(Path(t)), out)
            listing = "\n".join(list_squashfs(out))
            self.assertIn("/usr/bin/app", listing)
            self.assertIn("/host-logs", listing)
            self.assertIn("root/root", listing)
            dest = Path(t) / "x"
            subprocess.run(
                ["unsquashfs", "-q", "-n", "-d", str(dest), str(out)], check=True
            )
            self.assertIn("override", (dest / "usr/bin/app").read_text())


class SquashfsOptionsTest(unittest.TestCase):
    def test_big_blocks_and_the_x86_filter_only_on_x86(self):
        from aember.manifest import parse
        from aember.rootfs import squashfs_options

        def opts(**kw):
            data = {"name": "a", "rootfs": {"dir": "s"}, "command": ["/a"], **kw}
            return squashfs_options(parse(data, Path("/p")))

        self.assertEqual(opts(), ["-b", "1M", "-Xdict-size", "100%", "-Xbcj", "x86"])
        self.assertEqual(
            opts(arch="aarch64-poky-linux"), ["-b", "1M", "-Xdict-size", "100%"]
        )
        self.assertEqual(opts(compression="zstd"), ["-b", "1M"])


if __name__ == "__main__":
    unittest.main()
