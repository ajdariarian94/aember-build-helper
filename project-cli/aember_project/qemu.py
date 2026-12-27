"""`aember qemu`: boot the container in a released aember image, no aember
checkout needed.

A release's aember-app-<arch>-Release-v<V>.tar.gz is a bootable image
(kernel, initramfs, rootfs image) plus qemu.json, the QEMU command for that
architecture (aember's doc/app-contract.md). This module copies the rootfs
image, puts the packed `.aember` into /var/lib/aember/packages/ and its
entry into /etc/aember/containers.json (with "allow_unsigned": true, for a
development build), all with debugfs on the image file (no root, no
mount), and boots it: in a window, headless on this terminal, or with
--check, headless until the console says the container runs.
"""

from __future__ import annotations

import json
import logging
import shutil
import struct
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from aember_project import build
from aember_project.project import Project

log = logging.getLogger("aember.qemu")

QEMU_JSON = "qemu.json"
PACKAGES = "/var/lib/aember/packages"
CONTAINERS_JSON = "/etc/aember/containers.json"
FILES = {
    "{kernel}": "kernel",
    "{initrd}": "aember-initramfs.cpio.gz",
    "{rootfs}": "aember-rootfs.img",
}


# ---------------------------------------------------------------------------
# The released image
# ---------------------------------------------------------------------------


def asset_name(arch: str, version: str) -> str:
    return f"aember-app-{arch}-Release-v{version}.tar.gz"


def asset_url(repo: str, arch: str, version: str) -> str:
    return (
        f"https://github.com/{repo}/releases/download/v{version}/"
        f"{asset_name(arch, version)}"
    )


def image_dir(root: Path, arch: str, version: str) -> Path:
    return root / "build" / "aember-image" / arch / f"v{version}"


def fetch_image(project: Project, arch: str, version: str) -> Path:
    """The release's image for @p arch, downloaded once."""
    dest = image_dir(project.root, arch, version)
    if (dest / QEMU_JSON).exists():
        return dest
    url = asset_url(project.aember_repo, arch, version)
    log.info("Downloading %s", url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir()
    with tempfile.TemporaryFile() as tmp:
        with urllib.request.urlopen(url) as resp:
            shutil.copyfileobj(resp, tmp)
        tmp.seek(0)
        with tarfile.open(fileobj=tmp, mode="r:gz") as tar:
            if hasattr(tarfile, "data_filter"):  # 3.10.12+
                tar.extractall(part, filter="data")
            else:
                tar.extractall(part)
    if not (part / QEMU_JSON).exists():
        raise ValueError(
            f"aember v{version} has no {QEMU_JSON} (it came with aember v0.15.0); "
            "use a newer --aember-version or --image <aember build/package/<arch>/Release>"
        )
    shutil.rmtree(dest, ignore_errors=True)
    part.rename(dest)
    return dest


def load_qemu_json(image: Path) -> dict:
    path = image / QEMU_JSON
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: not an aember image of v0.15.0+")
    data = json.loads(path.read_text())
    if data.get("format") != 1:
        raise ValueError(f"{path}: unknown format {data.get('format')!r}")
    return data


# ---------------------------------------------------------------------------
# Partitions and files in the image (debugfs, no root)
# ---------------------------------------------------------------------------


def partitions(disk: Path) -> dict[str, tuple[int, int]]:
    """GPT partition name -> (offset, size) in bytes; {} for no GPT."""
    with disk.open("rb") as f:
        f.seek(512)
        header = f.read(92)
        if header[:8] != b"EFI PART":
            return {}
        lba, count, size = struct.unpack("<QII", header[72:88])
        f.seek(lba * 512)
        out = {}
        for _ in range(count):
            entry = f.read(size)
            first, last = struct.unpack("<QQ", entry[32:48])
            if first:
                name = entry[56:128].decode("utf-16-le").rstrip("\0")
                out[name] = (first * 512, (last - first + 1) * 512)
        return out


def mbr_first_partition(disk: Path) -> int:
    with disk.open("rb") as f:
        mbr = f.read(512)
    if mbr[510:512] != b"\x55\xaa":
        return 0  # a bare file system
    (lba,) = struct.unpack("<I", mbr[454:458])
    return lba * 512


def locate(disk: Path, path: str) -> tuple[int, str]:
    """(offset of the file system holding @p path, path inside it). An A/B
    disk keeps /var/lib on aember-data, the rest on aember-a."""
    parts = partitions(disk)
    if "aember-a" in parts:
        if path.startswith("/var/lib/") and "aember-data" in parts:
            return parts["aember-data"][0], path[len("/var/lib") :]
        return parts["aember-a"][0], path
    return mbr_first_partition(disk), path


def debugfs(disk: Path, offset: int, commands: list[str]) -> str:
    """Run debugfs commands on the file system at @p offset of @p disk."""
    res = subprocess.run(
        ["debugfs", "-w", "-f", "-", f"{disk}?offset={offset}"],
        input="\n".join(commands) + "\n",
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise ValueError(f"debugfs failed on {disk}: {res.stderr.strip()}")
    return res.stdout


def read_file(disk: Path, path: str) -> str:
    offset, inner = locate(disk, path)
    res = subprocess.run(
        ["debugfs", "-R", f"cat {inner}", f"{disk}?offset={offset}"],
        capture_output=True,
        text=True,
    )
    return res.stdout


def write_file(disk: Path, path: str, local: Path, mode: str = "0100644") -> None:
    """@p local at @p path in the image, owned by root (replaces a file)."""
    offset, inner = locate(disk, path)
    parts = inner.strip("/").split("/")[:-1]
    mkdirs = ["mkdir /" + "/".join(parts[: i + 1]) for i in range(len(parts))]
    debugfs(
        disk,
        offset,
        [
            *mkdirs,  # mkdir -p (existing ones only print an error)
            f"rm {inner}",
            f"write {local} {inner}",
            f"sif {inner} uid 0",
            f"sif {inner} gid 0",
            f"sif {inner} mode {mode}",
        ],
    )
    out = subprocess.run(
        ["debugfs", "-R", f"stat {inner}", f"{disk}?offset={offset}"],
        capture_output=True,
        text=True,
    ).stdout
    if f"Size: {local.stat().st_size}" not in out:
        raise ValueError(f"couldn't write {path} into {disk} (full file system?)")


def merged_containers_json(text: str, entry: dict) -> dict:
    """The board's containers.json with @p entry (replacing one of the same
    name) and unsigned packages allowed (a development build)."""
    board = json.loads(text) if text.strip() else {}
    others = [c for c in board.get("containers", []) if c.get("name") != entry["name"]]
    board["containers"] = [*others, entry]
    board["allow_unsigned"] = True
    return board


def bundle_files(bundle: Path) -> tuple[Path, Path]:
    """A packed container's directory (aember-out/<arch>/<name>/): its
    package and its containers.json entry."""
    entry_file = bundle / "container.json"
    packages = sorted(bundle.glob("*.aember"))
    if not entry_file.is_file() or len(packages) != 1:
        raise FileNotFoundError(
            f"{bundle}: no packed container (one .aember and container.json)"
        )
    return packages[0], entry_file


def parse_file_arg(arg: str) -> tuple[Path, str]:
    """`--file LOCAL:PATH`: a local file and where it goes in the image."""
    local, sep, inner = arg.rpartition(":")
    if not sep or not local or not inner.startswith("/"):
        raise ValueError(f"--file {arg!r}: LOCAL:/path/in/image")
    if not Path(local).is_file():
        raise FileNotFoundError(f"--file: {local} not found")
    return Path(local), inner


def prepare(
    project: Project,
    arch: str,
    image: Path,
    work: Path,
    others: list[Path] | None = None,
    files: list[tuple[Path, str]] | None = None,
) -> Path:
    """A copy of @p image's rootfs with this repository's packed container,
    @p others (more packed containers' directories, e.g. aember-auth for
    the fleet) and @p files (local file, path in the image: their
    configuration)."""
    own = build.out_dir(project.root, arch) / project.name
    if not (own / f"{project.name}.aember").exists():
        raise FileNotFoundError(
            f"{own / (project.name + '.aember')} not found: run `aember all -a {arch}` first"
        )
    bundles = [bundle_files(b) for b in [*(others or []), own]]
    work.mkdir(parents=True, exist_ok=True)
    disk = work / FILES["{rootfs}"]
    disk.unlink(missing_ok=True)
    subprocess.run(
        ["cp", "--sparse=always", str(image / FILES["{rootfs}"]), str(disk)],
        check=True,
    )
    text = read_file(disk, CONTAINERS_JSON)
    for _, entry_file in bundles:
        text = json.dumps(
            merged_containers_json(text, json.loads(entry_file.read_text()))
        )
    board_file = work / "containers.json"
    board_file.write_text(json.dumps(json.loads(text), indent=2) + "\n")
    write_file(disk, CONTAINERS_JSON, board_file)
    for package, _ in bundles:
        write_file(disk, f"{PACKAGES}/{package.name}", package)
    for local, inner in files or []:
        write_file(disk, inner, local)
    names = ", ".join(p.name for p, _ in bundles)
    log.info("%s and their containers.json entries are in %s", names, disk)
    return disk


# ---------------------------------------------------------------------------
# Booting
# ---------------------------------------------------------------------------


def command(template: list[str], image: Path, disk: Path) -> list[str]:
    paths = {ph: str(image / name) for ph, name in FILES.items()}
    paths["{rootfs}"] = str(disk)
    out = []
    for arg in template:
        for ph, path in paths.items():
            arg = arg.replace(ph, path)
        out.append(arg)
    return out


def wait_for_line(
    proc: subprocess.Popen, wanted: str, timeout: float, log_file: Path
) -> bool:
    """Read @p proc's output into @p log_file until a line has @p wanted."""
    found = threading.Event()

    def reader() -> None:
        with log_file.open("w", errors="replace") as out:
            for line in proc.stdout:  # type: ignore[union-attr]
                out.write(line)
                out.flush()
                if wanted in line:
                    found.set()

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and proc.poll() is None:
        if found.wait(0.5):
            return True
    return found.is_set()


def run(
    project: Project,
    arch: str,
    version: str,
    local_image: Path | None,
    mode: str,
    timeout: float,
    others: list[Path] | None = None,
    files: list[tuple[Path, str]] | None = None,
) -> bool:
    """Boot this repository's container in aember; @p mode: window,
    headless or check. Returns False when --check didn't see it running."""
    image = local_image or fetch_image(project, arch, version)
    spec = load_qemu_json(image)
    work = project.root / "build" / "qemu" / arch
    disk = prepare(project, arch, image, work, others, files)
    cmd = command(spec["headless" if mode != "window" else "window"], image, disk)
    log.debug("%s", " ".join(cmd))
    if mode != "check":
        log.info("Booting aember with %s (%s); close QEMU to stop", project.name, mode)
        subprocess.run(cmd)
        return True
    wanted = spec["container_running"].replace("{name}", project.name)
    console = work / "console.log"
    log.info("Booting headless; waiting %ds for %r", timeout, wanted)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    try:
        ok = wait_for_line(proc, wanted, timeout, console)
    finally:
        proc.kill()
        proc.wait()
    tail = console.read_text(errors="replace").splitlines()[-25:]
    if ok:
        log.info("%s is running in aember (console: %s)", project.name, console)
    else:
        log.error(
            "%s didn't reach running; console's end:\n%s", project.name, "\n".join(tail)
        )
    return ok
