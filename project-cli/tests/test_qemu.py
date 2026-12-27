"""`aember qemu`: the image is prepared with debugfs (no root, no mount)."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from aember_project import Project, qemu

MB = 1 << 20
HAVE_E2FS = bool(shutil.which("mke2fs") and shutil.which("debugfs"))


def gpt_disk(path: Path, parts: list[tuple[str, int, int]]) -> None:
    """A disk with a minimal GPT (what qemu.partitions reads) of @p parts:
    (name, offset, size), each an ext4 file system."""
    end = max(off + size for _, off, size in parts)
    with path.open("wb") as f:
        f.truncate(end)
        header = bytearray(92)
        header[:8] = b"EFI PART"
        struct.pack_into("<QII", header, 72, 2, len(parts), 128)
        f.seek(512)
        f.write(header)
        f.seek(1024)
        for name, off, size in parts:
            entry = bytearray(128)
            struct.pack_into("<QQ", entry, 32, off // 512, (off + size) // 512 - 1)
            entry[56 : 56 + 2 * len(name)] = name.encode("utf-16-le")
            f.write(entry)
    for _, off, size in parts:
        subprocess.run(
            [
                "mke2fs",
                "-q",
                "-F",
                "-t",
                "ext4",
                "-E",
                f"offset={off}",
                str(path),
                f"{size // 1024}k",
            ],
            check=True,
        )


class PureTest(unittest.TestCase):
    def test_asset_and_command_placeholders(self):
        self.assertEqual(
            qemu.asset_url("o/aember", "x64-poky-linux", "0.15.0"),
            "https://github.com/o/aember/releases/download/v0.15.0/"
            "aember-app-x64-poky-linux-Release-v0.15.0.tar.gz",
        )
        cmd = qemu.command(
            ["q", "-kernel", "{kernel}", "-drive", "file={rootfs},if=ide"],
            Path("/img"),
            Path("/w/disk.img"),
        )
        self.assertEqual(
            cmd, ["q", "-kernel", "/img/kernel", "-drive", "file=/w/disk.img,if=ide"]
        )

    def test_containers_json_gets_the_entry_and_allows_unsigned(self):
        board = json.dumps({"containers": [{"name": "a"}, {"name": "demo", "old": 1}]})
        merged = qemu.merged_containers_json(board, {"name": "demo"})
        self.assertEqual(merged["containers"], [{"name": "a"}, {"name": "demo"}])
        self.assertTrue(merged["allow_unsigned"])
        self.assertEqual(
            qemu.merged_containers_json("", {"name": "d"})["containers"],
            [{"name": "d"}],
        )

    def test_file_and_bundle_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "auth.json"
            local.write_text("{}")
            self.assertEqual(
                qemu.parse_file_arg(f"{local}:/etc/aember/auth/auth.json"),
                (local, "/etc/aember/auth/auth.json"),
            )
            for bad in ("nocolon", f"{local}:relative", ":/etc/x"):
                with self.assertRaises(ValueError):
                    qemu.parse_file_arg(bad)
            with self.assertRaises(FileNotFoundError):
                qemu.parse_file_arg(f"{tmp}/missing:/etc/x")
            with self.assertRaises(FileNotFoundError):
                qemu.bundle_files(Path(tmp))

    def test_an_old_image_without_qemu_json_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(FileNotFoundError, "v0.15.0"):
                qemu.load_qemu_json(Path(tmp))


@unittest.skipUnless(HAVE_E2FS, "needs mke2fs and debugfs")
class ImageTest(unittest.TestCase):
    def test_package_and_entry_land_on_the_right_partitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "image"
            image.mkdir()
            disk = image / "aember-rootfs.img"
            gpt_disk(
                disk,
                [
                    ("aember-a", MB, 8 * MB),
                    ("aember-b", 9 * MB, MB),
                    ("aember-data", 10 * MB, 8 * MB),
                ],
            )
            board = root / "board.json"
            board.write_text(json.dumps({"containers": [{"name": "aember-stats"}]}))
            qemu.write_file(disk, qemu.CONTAINERS_JSON, board)

            bundle = root / "build" / "aember-out" / "x64-poky-linux" / "demo"
            bundle.mkdir(parents=True)
            (bundle / "demo.aember").write_bytes(b"pkg" * 1000)
            (bundle / "container.json").write_text(json.dumps({"name": "demo"}))
            project = Project("demo", "1.0.0", root=root)
            out = qemu.prepare(project, "x64-poky-linux", image, root / "work")

            names = [
                c["name"]
                for c in json.loads(qemu.read_file(out, qemu.CONTAINERS_JSON))[
                    "containers"
                ]
            ]
            self.assertEqual(names, ["aember-stats", "demo"])
            # /var/lib is the data partition: the package is there, as root.
            data = qemu.partitions(out)["aember-data"][0]
            stat = subprocess.run(
                [
                    "debugfs",
                    "-R",
                    "stat /aember/packages/demo.aember",
                    f"{out}?offset={data}",
                ],
                capture_output=True,
                text=True,
            ).stdout
            self.assertIn("Size: 3000", stat)
            self.assertIn("User:     0", stat)
            # The released image itself stays as it was.
            self.assertNotIn("demo", qemu.read_file(disk, qemu.CONTAINERS_JSON))

            # More containers and configuration files (the fleet).
            other = root / "auth-out" / "aember-auth"
            other.mkdir(parents=True)
            (other / "aember-auth.aember").write_bytes(b"auth")
            (other / "container.json").write_text(json.dumps({"name": "aember-auth"}))
            config = root / "auth.json"
            config.write_text('{"server": "https://localhost:8443"}')
            out = qemu.prepare(
                project,
                "x64-poky-linux",
                image,
                root / "work",
                [other],
                [(config, "/etc/aember/auth/auth.json")],
            )
            names = [
                c["name"]
                for c in json.loads(qemu.read_file(out, qemu.CONTAINERS_JSON))[
                    "containers"
                ]
            ]
            self.assertEqual(names, ["aember-stats", "aember-auth", "demo"])
            self.assertEqual(
                qemu.read_file(out, "/etc/aember/auth/auth.json"),
                '{"server": "https://localhost:8443"}',
            )


if __name__ == "__main__":
    unittest.main()
