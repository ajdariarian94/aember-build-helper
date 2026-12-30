"""`aember`: the command line of a container repository (its
aember-cli/run.py calls `main` with the repository's `Project`).

    aember sdk -a <arch>        fetch and install the aember-resources SDK
    aember build -a <arch>      cross-build and stage the install
    aember pack -a <arch>       pack the staged install as an aember container
    aember install -a <arch> <aember checkout>
    aember sign -a <arch> --version V --release-key FILE   release it for a fleet
    aember test                 the C++ unit tests (host compiler or x64 SDK)
    aember mutate [-n N]        mutation testing of those unit tests
    aember all -a <arch>        sdk + build + pack
    aember qemu -a <arch> [--check]  boot it in a released aember (QEMU)
"""

from __future__ import annotations

import argparse
import logging
import subprocess
from pathlib import Path

from aember_project import build, dev, mutate, qemu, sdk
from aember_project.project import Project

log = logging.getLogger("aember")


def main(project: Project, argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aember", description=f"{project.name} tools")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="command", required=True)

    def arch_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("-a", "--arch", default="x64-poky-linux", choices=sdk.ARCHS)

    p = sub.add_parser("sdk", help="fetch and install an SDK")
    arch_arg(p)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("build", help="cross-build and stage")
    arch_arg(p)
    p.add_argument("--build-type", default="Release", choices=["Release", "Debug"])
    p = sub.add_parser("pack", help="pack the staged install as a container")
    arch_arg(p)
    p = sub.add_parser("install", help="install the container into aember")
    arch_arg(p)
    p.add_argument("target", type=Path, help="aember checkout or rootfs overlay")
    p = sub.add_parser("sign", help="release the packed container for a fleet")
    arch_arg(p)
    p.add_argument("--version", required=True)
    p.add_argument(
        "--release-key", type=Path, help="default: $AEMBER_RELEASE_KEY (a .key file)"
    )
    p = sub.add_parser("all", help="sdk + build + pack")
    arch_arg(p)
    p = sub.add_parser("test", help="unit tests")
    p.add_argument(
        "--sanitize", action="store_true", help="C++ tests with ASan + UBSan"
    )
    p = sub.add_parser("mutate", help="mutation testing of the unit tests")
    p.add_argument("-n", "--max", type=int, default=0, help="a sample (0: all)")
    p.add_argument("--seed", type=int, default=1, help="same seed, same sample")
    p.add_argument("--timeout", type=float, default=120, help="seconds per suite")
    p.add_argument(
        "-f", "--file", action="append", help="only sources whose path has this"
    )

    p = sub.add_parser("dev", help="build for x64 and run the app here (no QEMU)")
    p.add_argument(
        "--vnc",
        metavar="WxH[:PORT]",
        help="Qt UIs: draw into a VNC server (e.g. 800x480; port 5900)",
    )
    p.add_argument("args", nargs=argparse.REMAINDER, help="-- the app's arguments")

    p = sub.add_parser("qemu", help="boot the packed container in aember (QEMU)")
    arch_arg(p)
    p.add_argument(
        "--aember-version",
        default=project.aember_version,
        help=f"the aember release to boot (default {project.aember_version})",
    )
    p.add_argument(
        "--image",
        type=Path,
        help="an aember package dir instead of the release "
        "(an aember checkout's build/package/<arch>/Release)",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true", help="console here, no window")
    mode.add_argument(
        "--check", action="store_true", help="headless; pass when the container runs"
    )
    p.add_argument("--timeout", type=float, default=180, help="seconds for --check")
    p.add_argument(
        "--with",
        dest="others",
        type=Path,
        action="append",
        default=[],
        metavar="DIR",
        help="another packed container too (its aember-out/<arch>/<name>/ dir)",
    )
    p.add_argument(
        "--file",
        dest="files",
        action="append",
        default=[],
        metavar="LOCAL:PATH",
        help="a file into the image (configuration, e.g. auth.json)",
    )

    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        if args.command == "sdk":
            sdk.fetch(project, args.arch, force=args.force)
        elif args.command == "build":
            build.cross_build(project, args.arch, args.build_type)
        elif args.command == "pack":
            log.info("Packed %s", build.pack(project, args.arch))
        elif args.command == "install":
            build.install(project, args.arch, args.target)
        elif args.command == "sign":
            build.sign(project, args.arch, args.version, args.release_key)
        elif args.command == "all":
            sdk.fetch(project, args.arch)
            build.cross_build(project, args.arch)
            log.info("Packed %s", build.pack(project, args.arch))
        elif args.command == "test":
            tests = build.sdk_tests if project.tests == "sdk" else build.host_tests
            tests(project.root, sanitize=args.sanitize)
        elif args.command == "qemu":
            mode = "check" if args.check else "headless" if args.headless else "window"
            files = [qemu.parse_file_arg(f) for f in args.files]
            if not qemu.run(
                project,
                args.arch,
                args.aember_version,
                args.image,
                mode,
                args.timeout,
                args.others,
                files,
            ):
                return 1
        elif args.command == "dev":
            extra = args.args[1:] if args.args[:1] == ["--"] else args.args
            dev.run(project, extra, args.vnc)
        elif args.command == "mutate":
            mutate.mutate(project, args.max, args.seed, args.timeout, args.file)
    except (FileNotFoundError, ValueError) as e:
        log.error("%s", e)
        return 1
    except subprocess.CalledProcessError as e:
        log.error("command failed (exit %s): %s", e.returncode, e.cmd)
        return 1
    return 0
