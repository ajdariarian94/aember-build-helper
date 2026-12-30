"""
Fleet releases: a package plus the fleet's release signature, in one file to
upload to an aember-fleet server (its web page or `aember-fleet upload`).

    <one line of JSON> \\n <the package, byte for byte>

The line is {"format": "aember-release-v1", "manifest": ..., "signature": ...},
both base64. The manifest says which container, version and target the
package is; the signature (Ed25519, the fleet's release key) covers its exact
bytes. Server and devices check both, so the private key is only needed
here, never on the server or in a browser.

The manifest's form is aember-fleet's `security.canonical_manifest`: change
both together (each repository tests the same known signature).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

from . import aember_package, ed25519
from .aember_package import PackageError

FORMAT = "aember-release-v1"
EXTENSION = ".aember-release"
# A system image (aember's `aember app pack`) is released under this name.
SYSTEM_NAME = "aember-os"
SYSTEM_EXTENSION = ".aember-os"
VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z._+-]{0,63}")
MAX_HEADER = 4096


def canonical_manifest(
    container: str, version: str, arch: str, sha256: str, size: int
) -> str:
    """The bytes a release signature covers."""
    return json.dumps(
        {
            "arch": arch,
            "container": container,
            "sha256": sha256,
            "size": size,
            "version": version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            sha.update(chunk)
    return sha.hexdigest()


def container_name(package: Path) -> str:
    """Whose release @p package is: the name in its config.json (the file may
    be called <name>-<arch>.aember), or aember-os for a system image."""
    if package.name.endswith(SYSTEM_EXTENSION):
        return SYSTEM_NAME
    with tempfile.TemporaryDirectory() as tmp:
        name = aember_package.extract(package, Path(tmp)).get("name")
    if not isinstance(name, str) or not name:
        raise PackageError(f'{package}: config.json has no "name"')
    return name


def sign(package: Path, version: str, arch: str, seed: bytes, out_dir: Path) -> Path:
    """Write <name>-<version>-<arch>.aember-release into @p out_dir: @p package
    released as @p version for @p arch, signed with @p seed."""
    if not VERSION.fullmatch(version):
        raise PackageError(
            f"version '{version}': use letters, digits, '.', '_', '+' and '-' "
            "(at most 64)"
        )
    if not package.is_file():
        raise PackageError(f"{package} not found")
    # Also refuses a file that isn't a package, or is cut short.
    aember_package.read_footer(package)
    name = container_name(package)
    manifest = canonical_manifest(
        name, version, arch, _sha256(package), package.stat().st_size
    ).encode()
    header = {
        "format": FORMAT,
        "manifest": base64.b64encode(manifest).decode(),
        "signature": base64.b64encode(ed25519.sign(seed, manifest)).decode(),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{name}-{version}-{arch}{EXTENSION}"
    tmp = out.with_name(out.name + ".tmp")
    with open(tmp, "wb") as f, open(package, "rb") as p:
        f.write(json.dumps(header).encode() + b"\n")
        shutil.copyfileobj(p, f)
    tmp.replace(out)
    return out


def read(path: Path, public_key: bytes) -> tuple[dict, bytes]:
    """@p path's manifest and package, checked like server and device do."""
    with open(path, "rb") as f:
        line = f.readline(MAX_HEADER)
        package = f.read()
    try:
        header = json.loads(line)
        if header["format"] != FORMAT:
            raise ValueError("unknown format")
        manifest = base64.b64decode(header["manifest"], validate=True)
        signature = base64.b64decode(header["signature"], validate=True)
    except (ValueError, KeyError, TypeError) as e:
        raise PackageError(f"{path}: not an {EXTENSION} file ({e})") from e
    if not ed25519.verify(public_key, manifest, signature):
        raise PackageError(f"{path}: bad release signature")
    fields = json.loads(manifest)
    if (
        fields["size"] != len(package)
        or fields["sha256"] != hashlib.sha256(package).hexdigest()
    ):
        raise PackageError(f"{path}: damaged (doesn't match its manifest)")
    return fields, package
