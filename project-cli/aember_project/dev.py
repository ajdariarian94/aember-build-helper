"""`aember dev`: the app on this machine, without QEMU or aember.

Builds and installs the container's program with the x64 SDK (Debug) and runs it here
through the SDK's loader, with the sysroot's libraries, the manifest's
`env` and the arguments given after `--`. A Qt UI can draw into a VNC
server (`--vnc`: Qt's vnc platform, in every SDK) to watch and click it in
any VNC viewer; fake inputs are the app's own options (aember-clock's
`--offline --at`, a fake stats socket for aember-monitor).
"""

from __future__ import annotations

import json
import logging
import os
import shlex
from pathlib import Path

from aember_project import build, sdk
from aember_project.project import Project

log = logging.getLogger("aember_project.dev")

DEV_ARCH = "x64-poky-linux"


def dev_dir(root: Path) -> Path:
    return build.build_dir(root, DEV_ARCH, "Debug-dev")


def manifest(root: Path) -> dict:
    path = root / "aember-container.json"
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"{path}: not a JSON object")
    return data


def program(root: Path, bdir: Path) -> Path:
    """The built program the manifest's `command` starts (by file name)."""
    command = manifest(root).get("command")
    if not (isinstance(command, list) and command and isinstance(command[0], str)):
        raise ValueError('aember-container.json has no "command"')
    name = Path(command[0]).name
    found = sorted(p for p in bdir.rglob(name) if p.is_file() and os.access(p, os.X_OK))
    if not found:
        raise FileNotFoundError(f"{name} (the manifest's command) not built in {bdir}")
    return found[0]


def host_path(sysroot: Path, value: str) -> str:
    """A path inside the container (an absolute path the sysroot has, e.g.
    QT_PLUGIN_PATH=/usr/lib/plugins) as the sysroot's; anything else as is."""
    if value.startswith("/") and (sysroot / value.lstrip("/")).exists():
        return str(sysroot / value.lstrip("/"))
    return value


def command(
    root: Path, binary: Path, args: list[str], vnc: str | None
) -> tuple[list[str], dict[str, str]]:
    """@p binary through the SDK's loader, and its environment: the
    manifest's `env`, the sysroot's Qt plugins, Qt's vnc platform for @p vnc
    (`WxH` or `WxH:PORT`)."""
    sysroot = sdk.sysroot(root, DEV_ARCH)
    libs = ":".join(str(sysroot / d) for d in ("lib", "usr/lib"))
    env = {**os.environ, "QT_PLUGIN_PATH": str(sysroot / "usr/lib/plugins")}
    env.pop("LD_LIBRARY_PATH", None)
    app_env = manifest(root).get("env", {})
    if isinstance(app_env, dict):
        env.update({k: host_path(sysroot, str(v)) for k, v in app_env.items()})
    if vnc:
        size, _, port = vnc.partition(":")
        env["QT_QPA_PLATFORM"] = f"vnc:size={size}:port={port or 5900}"
    loader = str(sysroot / "lib" / build.TEST_LOADER)
    return [loader, "--library-path", libs, str(binary), *args], env


def run(project: Project, args: list[str], vnc: str | None) -> None:
    root = project.root
    sdk.fetch(project, DEV_ARCH)
    bdir = dev_dir(root)
    # Installed, so the program finds its data next to it as in the image
    # (<prefix>/share/<app>/...: aember-clock's fonts).
    stage = bdir / "stage"
    build.run_in_sdk(
        root,
        DEV_ARCH,
        [build.in_sdk(build.configure(root, bdir, "Debug", tests=False)),
         build.build_cmd(bdir),
         f"cmake --install {shlex.quote(str(bdir))} --prefix {shlex.quote(str(stage))}"],
    )  # fmt: skip
    cmd, env = command(root, program(root, stage), args, vnc)
    if vnc:
        log.info(
            "VNC on port %s: connect a viewer", env["QT_QPA_PLATFORM"].rsplit("=", 1)[1]
        )
    log.info("Running %s", Path(cmd[3]).name)
    build.run(cmd, root, env)
