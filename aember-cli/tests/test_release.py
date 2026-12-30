import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aember import aember_package, ed25519, release
from aember.aember_package import PackageError
from aember.cli import main

SEED = bytes(range(32))
ARCH = "x64-poky-linux"


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        image = self.dir / "image"
        image.write_bytes(b"squashfs" * 100)
        self.package = self.dir / "hello.aember"
        aember_package.write_package(
            self.package, {"name": "hello", "command": ["/x"]}, "# lxc\n", image
        )
        self.key = self.dir / "release.key"
        self.key.write_text(base64.b64encode(SEED).decode() + "\n")
        self.public = ed25519.public_key(SEED)

    def test_same_signature_as_aember_fleet(self):
        # Made by aember-fleet's security.py; its tests have the same value.
        manifest = release.canonical_manifest("hello", "1.2.0", ARCH, "ab" * 32, 1234)
        self.assertEqual(
            base64.b64encode(ed25519.sign(SEED, manifest.encode())).decode(),
            "BtcWggzm9aLcVm0ghg6o64lF45LZT95lW0l7JG4oFpcz6ZGUKQIpRuqp3ayDnr0K3uZL"
            "TgeNvyKe2KdLqaTBCw==",
        )

    def test_sign_and_read(self):
        out = release.sign(self.package, "1.2.0", ARCH, SEED, self.dir / "out")
        self.assertEqual(out.name, f"hello-1.2.0-{ARCH}.aember-release")
        fields, package = release.read(out, self.public)
        self.assertEqual(package, self.package.read_bytes())
        self.assertEqual(
            (fields["container"], fields["version"], fields["arch"]),
            ("hello", "1.2.0", ARCH),
        )

    def test_name_comes_from_the_package_not_the_file(self):
        renamed = self.package.rename(self.dir / f"hello-{ARCH}.aember")
        self.assertEqual(release.container_name(renamed), "hello")

    def test_system_image(self):
        image = self.package.rename(self.dir / "aember-os-x64-v1.aember-os")
        out = release.sign(image, "0.16.0", ARCH, SEED, self.dir)
        self.assertEqual(release.read(out, self.public)[0]["container"], "aember-os")

    def test_changes_are_found(self):
        out = release.sign(self.package, "1", ARCH, SEED, self.dir)
        good = out.read_bytes()
        with self.assertRaisesRegex(PackageError, "signature"):
            release.read(out, ed25519.public_key(bytes(32)))
        out.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
        with self.assertRaisesRegex(PackageError, "damaged"):
            release.read(out, self.public)
        out.write_bytes(self.package.read_bytes())
        with self.assertRaisesRegex(PackageError, "not an"):
            release.read(out, self.public)

    def test_refused(self):
        for version in ("", "a b", "../1", "-1", "x" * 65, "1\n"):
            with self.assertRaisesRegex(PackageError, "version"):
                release.sign(self.package, version, ARCH, SEED, self.dir)
        self.package.write_bytes(b"x" * 500)
        with self.assertRaises(PackageError):
            release.sign(self.package, "1", ARCH, SEED, self.dir)

    def test_cli(self):
        args = ["sign", str(self.package), "--version", "1", "--arch", ARCH]
        with mock.patch.dict(os.environ):
            os.environ.pop("AEMBER_RELEASE_KEY", None)
            self.assertEqual(main(args), 1)  # no key
        self.assertEqual(main([*args, "--release-key", str(self.dir / "no")]), 1)
        self.assertEqual(main([*args, "--release-key", str(self.key)]), 0)
        release.read(self.dir / f"hello-1-{ARCH}.aember-release", self.public)
        with mock.patch.dict(os.environ, {"AEMBER_RELEASE_KEY": str(self.key)}):
            self.assertEqual(main([*args, "-o", str(self.dir / "o")]), 0)


if __name__ == "__main__":
    unittest.main()
