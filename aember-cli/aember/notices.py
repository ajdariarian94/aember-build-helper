"""
Third-party notices inside a container: /usr/share/licenses/<name>/NOTICES.gz.

licensing/components.json lists what a container may carry (the C library,
libstdc++, Qt, TLS libraries, fonts, compiled-in libraries). A component is
in the notices when one of its ``detect`` globs matches a path in the image
(relative to its root) or the manifest's ``notices`` names it (libraries
compiled into the program, which no file shows). The text has the source
offer, one entry per component and each licence text once; gzip-compressed
(``zcat /usr/share/licenses/<name>/NOTICES.gz``). The engineering half of
licence compliance: it never decides what may ship.
"""

from __future__ import annotations

import fnmatch
import gzip
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

LICENSING = Path(__file__).parent / "licensing"

SOURCE_OFFER = (
    "Source code offer\n"
    "-----------------\n\n"
    "Some of the software in this container is licensed under the GNU GPL or\n"
    "LGPL. Their licences give you the right to the complete corresponding\n"
    "source code: on request the vendor of the device provides it, including\n"
    "the build configuration, for at least three years from the date the\n"
    "product was last shipped, for no more than the cost of distribution.\n"
)


@dataclass
class Component:
    id: str
    name: str
    version: str
    license: str
    url: str
    obligation: str
    texts: list[str]
    detect: list[str] = field(default_factory=list)
    note: str | None = None


def load_components(path: Path = LICENSING / "components.json") -> list[Component]:
    """The inventory; unknown keys and missing texts are errors (a typo
    would drop a notice silently)."""
    known = set(Component.__dataclass_fields__)
    out = []
    for entry in json.loads(path.read_text())["components"]:
        unknown = set(entry) - known
        if unknown:
            raise ValueError(f"{entry.get('id')}: unknown keys {sorted(unknown)}")
        c = Component(**entry)
        for t in c.texts:
            if not (path.parent / "texts" / f"{t}.txt").is_file():
                raise ValueError(f"{c.id}: no licence text {t}")
        out.append(c)
    return out


def present(
    components: list[Component], paths: list[str], named: list[str]
) -> list[Component]:
    """The components whose files are among @p paths or that @p named lists;
    an unknown name is an error."""
    ids = {c.id for c in components}
    unknown = sorted(set(named) - ids)
    if unknown:
        raise RuntimeError(f"notices: unknown components {', '.join(unknown)}")
    return [
        c
        for c in components
        if c.id in named or any(fnmatch.filter(paths, pat) for pat in c.detect)
    ]


def render(name: str, components: list[Component]) -> str:
    parts = [
        f"Third-party software in the {name} container\n",
        "=" * (len(name) + 41) + "\n\n",
        "The container's own program is under its vendor's licence. It also\n"
        "contains the software below, each under its own licence; the licence\n"
        "texts follow the list.\n\n",
        SOURCE_OFFER,
        "\nComponents\n----------\n",
    ]
    for c in components:
        parts.append(
            f"\n* {c.name} {c.version}\n"
            f"  Licence: {c.license}\n"
            f"  Source: {c.url}\n" + (f"  Note: {c.note}\n" if c.note else "")
        )
    parts.append("\nLicence texts\n-------------\n")
    for t in sorted({t for c in components for t in c.texts}):
        text = (LICENSING / "texts" / f"{t}.txt").read_text().strip()
        parts.append(f"\n=== {t} ===\n\n{text}\n")
    return "".join(parts)


def notices_path(name: str) -> str:
    return f"usr/share/licenses/{name}/NOTICES.gz"


def notices_gz(name: str, paths: list[str], named: list[str]) -> bytes | None:
    """NOTICES.gz for a container with these @p paths; None if nothing in
    it needs a notice."""
    components = present(load_components(), paths, named)
    if not components:
        return None
    buf = io.BytesIO()
    # mtime=0: the same content gives the same bytes (reproducible images).
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9, mtime=0) as f:
        f.write(render(name, components).encode())
    return buf.getvalue()
