import tempfile
import unittest
from pathlib import Path

from aember.manifest import Bridge, ManifestError, load, parse

BASE = Path("/proj")
# A valid manifest; the bad cases change one key of it.
VALID = {"name": "a", "rootfs": {"dir": "x"}, "command": ["/a"]}


def ok(**kw):
    data = {"name": "app", "rootfs": {"dir": "stage"}, "command": ["/app"]}
    data.update(kw)
    return parse(data, BASE)


class ManifestTest(unittest.TestCase):
    def test_minimal_dir_manifest_gets_aember_defaults(self):
        m = ok()
        self.assertEqual(m.arch, "x64-poky-linux")
        self.assertEqual(m.platform, "linux/amd64")
        self.assertEqual(m.dir, Path("/proj/stage"))
        self.assertEqual(m.network, "host")
        self.assertEqual(
            (m.restart_policy, m.stop_timeout, m.init), ("always", 10, True)
        )
        self.assertEqual(m.compression, "xz")

    def test_paths_are_relative_to_the_manifest(self):
        m = ok(
            files=[{"src": "build/app", "dst": "/usr/bin/app", "mode": "0755"}],
            libs={"sysroot": "/sdk/sysroot"},
        )
        self.assertEqual(m.files[0].src, Path("/proj/build/app"))
        self.assertEqual(m.files[0].mode, 0o755)
        self.assertEqual(m.sysroot, Path("/sdk/sysroot"))

    def test_docker_sources_may_leave_the_command_out(self):
        m = parse({"name": "a", "rootfs": {"docker_image": "alpine:3.20"}}, BASE)
        self.assertIsNone(m.command)
        m = parse({"name": "a", "rootfs": {"dockerfile": "Dockerfile"}}, BASE)
        self.assertEqual(m.context, BASE)

    def test_arch_override_and_platforms(self):
        self.assertEqual(ok(arch="aarch64-poky-linux").platform, "linux/arm64")
        m = parse(
            {"name": "a", "rootfs": {"dir": "x"}, "command": ["/a"]},
            BASE,
            arch="arm-poky-linux",
        )
        self.assertEqual(m.platform, "linux/arm/v7")

    def test_riscv64_and_musl_variants(self):
        # musl variants run the same instruction set as their glibc arch
        self.assertEqual(ok(arch="riscv64-poky-linux").platform, "linux/riscv64")
        for arch, platform in [
            ("x64-poky-linux-musl", "linux/amd64"),
            ("aarch64-poky-linux-musl", "linux/arm64"),
            ("arm-poky-linux-musl", "linux/arm/v7"),
            ("riscv64-poky-linux-musl", "linux/riscv64"),
        ]:
            self.assertEqual(ok(arch=arch).platform, platform)

    def test_bridge_network(self):
        m = ok(
            network={
                "bridge": "lxcbr0",
                "address": "10.0.3.20/24",
                "gateway": "10.0.3.1",
            }
        )
        self.assertEqual(m.network, Bridge("lxcbr0", "10.0.3.20/24", "10.0.3.1"))

    def test_errors(self):
        bad = [
            {"name": "Bad_Name", "rootfs": {"dir": "x"}, "command": ["/a"]},
            {"name": "a", "rootfs": {}, "command": ["/a"]},
            {**VALID, "rootfs": {"dir": "x", "docker_image": "y"}},
            {"name": "a", "rootfs": {"dir": "x"}},  # no command
            {**VALID, "arch": "riscv"},
            {**VALID, "network": "nat"},
            {**VALID, "restart_policy": "x"},
            {**VALID, "stop_timeout": -1},
            {**VALID, "env": {"A": 1}},
            {**VALID, "typo": 1},
            {"name": "a", "rootfs": {"dir": "x"}, "command": ["/a"],
             "files": [{"src": "a", "dst": "relative"}]},
        ]  # fmt: skip
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ManifestError):
                parse(data, BASE)

    def test_notices_is_a_list_of_names(self):
        self.assertEqual(ok(notices=["monocypher"]).notices, ["monocypher"])
        with self.assertRaises(ManifestError):
            ok(notices="monocypher")

    def test_host_dirs(self):
        m = ok(host_dirs=["/run/x", {"path": "/var/lib/y", "mode": "0700"}])
        self.assertEqual(
            m.host_dirs, ["/run/x", {"path": "/var/lib/y", "mode": "0700"}]
        )
        self.assertEqual(ok().host_dirs, [])
        for bad in (
            "/run/x",  # not a list
            ["/etc/x"],
            ["/run/../etc"],
            ["/run//x"],
            [{"path": "/run/x", "mode": 700}],
            [{"path": "/run/x", "mode": "0789"}],
            [{"path": "/run/x", "owner": "root"}],
            [42],
        ):
            with self.subTest(bad=bad), self.assertRaises(ManifestError):
                ok(host_dirs=bad)

    def test_load_reports_missing_and_broken_files(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaisesRegex(ManifestError, "not found"):
                load(Path(t) / "nope.json")
            bad = Path(t) / "bad.json"
            bad.write_text("{")
            with self.assertRaisesRegex(ManifestError, "invalid JSON"):
                load(bad)


if __name__ == "__main__":
    unittest.main()
