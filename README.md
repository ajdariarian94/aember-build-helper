# aember-build-helper

Pack your project into a container for an
[aember](https://github.com/ajdariarian94/aember) device
([website](https://ajdariarian94.github.io/aember-website/)). Add this
repository as a git submodule, describe the container in one JSON file, and
`aember-cli/run.py build` makes:

```
aember-out/<name>/
  <name>.aember        the package (image.squashfs, config.json, lxc.container.conf;
                       xz, optionally signed; aember's doc/aember-format.md)
  container.json       its entry for /etc/aember/containers.json
```

Python 3.10+ standard library only. Needs `mksquashfs` 4.6+, plus docker
for Docker sources and readelf for `"libs"` (aember's dev container has all
of them).

## Quick start

```bash
git submodule add https://github.com/ajdariarian94/aember-build-helper tools/aember-build-helper
tools/aember-build-helper/aember-cli/run.py init            # writes aember-container.json
tools/aember-build-helper/aember-cli/run.py build           # → aember-out/<name>/
tools/aember-build-helper/aember-cli/run.py install ../aember   # into a board's overlay
```

Then in aember: `aember app pack` and `aember app launch`. The app's output
is in `/var/log/aember-container-<name>.log` on the device.

**From a Dockerfile** (built for the target's platform; its `CMD`, `ENV`
and `WORKDIR` are used unless the manifest sets them):

```json
{ "name": "hello-docker", "rootfs": { "dockerfile": "Dockerfile", "context": "." } }
```

**From CMake with the aember SDK** (`"libs"` copies the shared libraries
the binaries need from the SDK's sysroot, so no base image is needed):

```cmake
list(APPEND CMAKE_MODULE_PATH ${CMAKE_SOURCE_DIR}/tools/aember-build-helper/cmake)
include(AemberContainer)
aember_container(hello-cmake MANIFEST ${CMAKE_SOURCE_DIR}/aember-container.json
                 DEPENDS hello-cmake)
```

Both are in `examples/`.

## The manifest (`aember-container.json`)

Paths are relative to the manifest's directory. `run.py check` validates it.

| Key | Default | Meaning |
|-----|---------|---------|
| `name` | required | lowercase letters, digits, `-`: directory, LXC name, hostname |
| `arch` | `x64-poky-linux` | `x64-poky-linux`, `aarch64-poky-linux`, `arm-poky-linux`, `riscv64-poky-linux`, or one of their `-musl` variants (`--arch` overrides) |
| `rootfs` | required | exactly one of `dockerfile` (+ `context`), `docker_image`, `dir` |
| `files` | `[]` | `{"src", "dst", "mode"}` copied over the rootfs |
| `libs` | none | `{"sysroot": ...}`: add the libraries the ELF files need |
| `command` | the image's | argv of the app; required for `dir` |
| `env`, `workdir` | `{}`, none | environment and working directory of the app |
| `network` | `host` | `host` (aember's network), `isolated` (loopback only), or `{"bridge": "lxcbr0", "address": "10.0.3.20/24", "gateway": "10.0.3.1"}` |
| `devices` | `[]` | device nodes bound in if present, e.g. `/dev/fb0` |
| `device_allow` | `[]` | `lxc.cgroup2.devices.allow` rules (makes the device filter an allow-list) |
| `lxc` | `[]` | extra raw `lxc.*` lines |
| `host_dirs` | `[]` | host directories the bind mounts need, created by containerd before each start: `"/run/x"` or `{"path": "/var/lib/x", "mode": "0700"}` (only under `/run/`, `/var/lib/`); use this, not `lxc.hook.*`, which aember refuses in unsigned packages |
| `notices` | `[]` | libraries compiled into the program, for the container's `/usr/share/licenses/<name>/NOTICES.gz` (ids from `aember-cli/aember/licensing/components.json`, e.g. `monocypher`, `nlohmann-json`); libraries in the image (C library, libstdc++, Qt, OpenSSL, mbedTLS, …) are found by themselves |
| `restart_policy` | `always` | `no`, `on-failure`, `always` |
| `max_restart_attempts`, `restart_delay` | `5`, `5` | restarts in a row (0 = no limit), seconds between them |
| `stop_timeout`, `init` | `10`, `true` | graceful stop time; run under aember's init wrapper (passes SIGTERM on) |
| `dependencies` | `[]` | containers that must run first |
| `services` | `[]` | aember services to start after, e.g. `["aember-netd"]` for the network |
| `console_log` | `true` | keep the app's output in `/var/log/aember-container-<name>.log` |
| `seccomp` | `true` | aember's default seccomp profile (`/etc/aember/seccomp/default`: no kernel modules, clock, swap, keyring…); `false` leaves it out |
| `compression` | `xz` | SquashFS compression: `xz`, `zstd`, `gzip` |

## Signing

`build --key <name>.key` (or `$AEMBER_PACKAGE_KEY`) signs the package with
Ed25519; the board needs `<name>.pub` in `etc/aember/keys/` (make a pair
with aember's `aember package keygen`). Unsigned packages only install on
boards with `"allow_unsigned": true`. `run.py verify PACKAGE --keys DIR`
checks a signature.

`.github/workflows/release-container.yml` is a reusable release workflow:
it builds every target, signs with the calling repository's
`AEMBER_SIGNING_KEY` secret, checks against `keys/aember-release.pub` and
publishes `<name>-<arch>.aember` on a `v*` tag.

### Releasing for a fleet

An [aember-fleet](https://github.com/ajdariarian94/aember-fleet) server only
takes releases signed with the fleet's release key. `sign` adds that signature
(which container, version and target this is) and writes one file to upload:

```bash
aember-cli/run.py sign aember-out/hello/hello.aember --version 1.2.0 \
    --arch x64-poky-linux --release-key release.key     # or $AEMBER_RELEASE_KEY
# → aember-out/hello/hello-1.2.0-x64-poky-linux.aember-release
```

The key stays on your machine: the server and the devices only check. The
package's own signature (`build --key`) is separate, and checked by the board.

## C++ container repositories

aember-stats, aember-monitor, aember-auth and aember-fleet's agent share one
CLI from `project-cli/`; each keeps only a small `aember-cli/run.py` that
names itself (`NAME`, `RESOURCES_VERSION`, `TESTS`):

```bash
aember-cli/run.py all -a aarch64-poky-linux     # SDK, cross build, pack
aember-cli/run.py install -a aarch64-poky-linux ../aember
aember-cli/run.py sign -a aarch64-poky-linux --version 1.2.0 --release-key release.key
aember-cli/run.py test                          # unit tests
aember-cli/run.py mutate                        # mutation testing of those tests
aember-cli/run.py qemu                          # boot it in a released aember (window)
aember-cli/run.py qemu --check                  # headless: passes once it runs (CI)
aember-cli/run.py dev -- --offline              # build for x64, run it here (no QEMU)
aember-cli/run.py dev --vnc 800x480             # a Qt UI in a VNC viewer (port 5900)
```

`dev` is the quickest loop: it builds and installs the program with the x64 SDK (Debug,
`build/x64-poky-linux/Debug-dev/stage`) and runs the one the manifest's
`command` names on this machine (installed, so it finds its data files), through the SDK's loader and sysroot,
with the manifest's `env` and the arguments after `--`. Nothing of aember
runs: sockets and devices the app expects are its own business (options
for fake inputs, a test server). `--vnc WxH[:PORT]` sets Qt's vnc platform
(in every SDK), so a UI can be watched and clicked in any VNC viewer.
Through the loader, `/proc/self/exe` is the loader: a program that finds
its files relative to itself should prefer an absolute `argv[0]` (the
loader passes the program's path there).

`qemu` needs no aember checkout: it downloads the aember release's image
for the architecture (`aember-app-<arch>-Release-v<V>.tar.gz`, from v0.15.0
with `qemu.json`, the QEMU command), copies its rootfs image, puts the
packed `.aember` into `/var/lib/aember/packages/` and its entry into
`/etc/aember/containers.json` with `"allow_unsigned": true` (debugfs: no
root, no mount) and boots it; aember's containerd installs the package at
its start. `--aember-version` picks another release (default: the
project's `aember_version`), `--image <dir>` an aember checkout's
`build/package/<arch>/Release` instead, `--headless` the console here.
`--with DIR` adds another packed container (its `aember-out/<arch>/<name>/`
directory, e.g. aember-auth and the fleet agent) and `--file LOCAL:PATH`
a file into the image (their configuration, e.g.
`auth.json:/etc/aember/auth/auth.json`), both repeatable.
Needs `qemu-system-*` and `debugfs` (e2fsprogs).

## Tests

```bash
python3 -m unittest discover -s aember-cli/tests -t aember-cli
python3 -m unittest discover -s project-cli/tests -t project-cli
tests/e2e/aember-qemu.sh /aember_ws/aember     # in aember's dev container: QEMU boot
```

Contributor details: [AGENTS.md](AGENTS.md).
