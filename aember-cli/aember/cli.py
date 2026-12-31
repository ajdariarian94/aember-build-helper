"""
aember (aember-build-helper): pack your project into an aember-ready LXC container.

    aember init                 write an example aember-container.json
    aember check                validate the manifest
    aember build                build the container's .aember into aember-out/<name>/
    aember install <aember>     add it to an aember board's rootfs overlay
    aember sign <package>       release it for an aember-fleet server

Python 3.10+ standard library only; needs mksquashfs (squashfs-tools 4.6+),
plus docker for Docker rootfs sources and readelf for "libs".
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
from pathlib import Path

from . import __version__, aember_package, contract, release
from .install import install, overlay_dir
from .manifest import EXAMPLE, PLATFORMS, Manifest, ManifestError, load
from .rootfs import build_squashfs

log = logging.getLogger("aember.cli")
DEFAULT_MANIFEST = "aember-container.json"
DEFAULT_OUT = "aember-out"


def build(m: Manifest, out_root: Path, key: Path | None = None) -> Path:
    """
    Build the bundle out_root/<name>/: <name>.aember (the package, signed
    with @p key, a .key file, unless None), container.json (its
    containers.json entry), and its config.json and lxc.container.conf
    for reading. Returns its directory.
    """
    bundle = out_root / m.name
    if bundle.exists():
        shutil.rmtree(bundle)
    bundle.mkdir(parents=True)
    log.info("Packing %s for %s (%s rootfs)", m.name, m.arch, m.source)
    image = bundle / "image.squashfs.tmp"
    config = build_squashfs(m, image)

    # A Docker image's own settings fill what the manifest leaves out.
    command = m.command or config.command
    if not command:
        raise ManifestError("no 'command' and the Docker image has none")
    if config.env:
        m.env = {**config.env, **m.env}
    if config.workdir and not m.workdir:
        m.workdir = config.workdir

    lxc = contract.lxc_config(m)
    settings = contract.config_json(m, command)
    seed = aember_package.read_private_key(key) if key else None
    package = bundle / contract.package_name(m.name)
    footer = aember_package.write_package(package, settings, lxc, image, seed)
    image.unlink()
    (bundle / "config.json").write_text(json.dumps(settings, indent=2) + "\n")
    (bundle / "lxc.container.conf").write_text(lxc)
    entry = contract.containers_entry(m)
    (bundle / "container.json").write_text(json.dumps(entry, indent=2) + "\n")
    log.info(
        "Built %s (%.1f MB, %s): %s",
        package.name,
        package.stat().st_size / 2**20,
        f"signed, key {footer.key_id.hex()}" if footer.signed else "unsigned",
        bundle,
    )
    return bundle


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aember", description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def manifest_args(p):
        p.add_argument("-m", "--manifest", type=Path, default=Path(DEFAULT_MANIFEST))
        p.add_argument("-a", "--arch", choices=list(PLATFORMS), help="Override 'arch'")

    p_init = sub.add_parser("init", help="Write an example manifest")
    p_init.add_argument("-m", "--manifest", type=Path, default=Path(DEFAULT_MANIFEST))
    p_init.add_argument("--name", default="hello")

    p_check = sub.add_parser("check", help="Validate the manifest")
    manifest_args(p_check)

    p_build = sub.add_parser("build", help="Build the container")
    manifest_args(p_build)
    p_build.add_argument("-o", "--out", type=Path, default=Path(DEFAULT_OUT))
    p_build.add_argument(
        "--rootfs-dir", type=Path, help="Use this directory as the rootfs (CMake)"
    )
    p_build.add_argument(
        "--key",
        type=Path,
        default=os.environ.get("AEMBER_PACKAGE_KEY") or None,
        help="Sign the package with this .key (default: $AEMBER_PACKAGE_KEY; "
        "none: unsigned, for boards with allow_unsigned)",
    )

    p_inst = sub.add_parser("install", help="Add a built container to aember")
    manifest_args(p_inst)
    p_inst.add_argument("target", type=Path, help="aember checkout or rootfs overlay")
    p_inst.add_argument("-o", "--out", type=Path, default=Path(DEFAULT_OUT))

    p_verify = sub.add_parser(
        "verify", help="Check a package's signature (exit 1 unless signed by a key)"
    )
    p_verify.add_argument("package", type=Path, help="The .aember file")
    p_verify.add_argument(
        "--keys", type=Path, required=True, help="Directory of trusted .pub files"
    )

    p_sign = sub.add_parser(
        "sign", help="Release a package for an aember-fleet server (one signed file)"
    )
    p_sign.add_argument("package", type=Path, help="The .aember (or .aember-os) file")
    p_sign.add_argument("--version", dest="release_version", required=True)
    p_sign.add_argument("-a", "--arch", choices=list(PLATFORMS), required=True)
    p_sign.add_argument(
        "--release-key",
        type=Path,
        default=os.environ.get("AEMBER_RELEASE_KEY") or None,
        help="The fleet's private release key (default: $AEMBER_RELEASE_KEY)",
    )
    p_sign.add_argument(
        "-o", "--out", type=Path, help="Directory (default: the package's)"
    )

    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="aember: %(message)s",
    )
    try:
        if args.cmd == "init":
            if args.manifest.exists():
                raise ManifestError(f"{args.manifest} exists already")
            data = {**EXAMPLE, "name": args.name}
            args.manifest.write_text(json.dumps(data, indent=2) + "\n")
            log.info("Wrote %s: edit it, then run aember build", args.manifest)
            return 0

        if args.cmd == "verify":
            keys = aember_package.load_keys(args.keys)
            if not keys:
                raise ManifestError(f"no .pub keys in {args.keys}")
            signed_by = aember_package.verify(args.package, keys)
            log.info("%s: signed by %s", args.package, signed_by)
            return 0

        if args.cmd == "sign":
            if args.release_key is None:
                raise ManifestError("--release-key (or $AEMBER_RELEASE_KEY) is missing")
            if not args.release_key.is_file():
                raise ManifestError(f"{args.release_key} not found")
            out = release.sign(
                args.package,
                args.release_version,
                args.arch,
                aember_package.read_private_key(args.release_key),
                args.out or args.package.parent,
            )
            if not aember_package.read_footer(args.package).signed:
                log.warning(
                    "warning: the package itself is unsigned: only boards with "
                    "allow_unsigned install it (aember build --key)"
                )
            log.info("Signed %s: upload it to the fleet server", out)
            return 0

        m = load(args.manifest, args.arch)
        if args.cmd == "check":
            log.info(
                "%s: OK (%s, %s, %s rootfs)", args.manifest, m.name, m.arch, m.source
            )
        elif args.cmd == "build":
            if args.rootfs_dir:
                m.source, m.dir = "dir", args.rootfs_dir.resolve()
                m.docker_image = m.dockerfile = None
                if not m.command:
                    raise ManifestError("--rootfs-dir needs 'command' in the manifest")
            build(m, args.out, args.key)
        elif args.cmd == "install":
            bundle = args.out / m.name
            if not (bundle / contract.package_name(m.name)).exists():
                raise ManifestError(f"{bundle}: not built yet (aember build)")
            overlay = overlay_dir(args.target, m.arch)
            for w in install(bundle, overlay):
                log.warning("warning: %s", w)
            log.info(
                "Installed %s into %s. In aember: aember app pack, then launch "
                "(or build a board image).",
                m.name,
                overlay,
            )
    except (ManifestError, RuntimeError, aember_package.PackageError) as e:
        log.error("error: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
