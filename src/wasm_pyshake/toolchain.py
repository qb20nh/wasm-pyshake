"""Downloads, commands and cached build steps."""

from __future__ import annotations

import fcntl
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path

from wasm_pyshake.wasm import close

EMSDK = "5.0.3"
EMSDK_SHA = "9a44a58bca0a3ea594ea7340d9a726cb58c772144dd37406d1c4e921823a75eb"
GITHUB = "https://github.com"

# Flags that every C file is compiled and linked with. Link-time optimisation
# lets the linker drop unused code across all libraries.
COMMON = ["-flto", "-sSUPPORT_LONGJMP=wasm"]


class Toolchain:
    """A folder with downloads and finished build steps, which later builds reuse."""

    def __init__(self, work: Path):
        self.work = work.resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        self.jobs = os.cpu_count() or 1

    def fetch(self, name: str, sha256: str, url: str) -> Path:
        """Download and unpack an archive, unless that is done already."""
        folder = self.work / name
        done = folder / ".unpacked"
        if done.exists():
            return folder
        with self._alone(name):
            if not done.exists():
                self._download(folder, done, sha256, url)
        return folder

    def _download(self, folder: Path, done: Path, sha256: str, url: str) -> None:
        print(f"Fetching {folder.name}", flush=True)
        archive = self.work / f"{folder.name}.tar.gz"
        with urllib.request.urlopen(url) as source, archive.open("wb") as target:
            shutil.copyfileobj(source, target)
        found = hashlib.sha256(archive.read_bytes()).hexdigest()
        if found != sha256:
            archive.unlink()
            sys.exit(f"{url} is not the expected file: its SHA-256 is {found}")
        with tarfile.open(archive) as files:
            files.extractall(folder, _without_top_folder(files), filter="data")
        archive.unlink()
        done.touch()

    def run(self, *command: str | Path, log: str, cwd: Path | None = None, **variables: str) -> None:
        """Run a command, and show the end of its output only when it fails."""
        path = self.work / f"{log}.log"
        environment = {**self.environment, **variables}
        with path.open("w") as output:
            done = subprocess.run(
                list(map(str, command)), cwd=cwd, env=environment, stdout=output, stderr=output
            )
        if done.returncode:
            lines = path.read_text(errors="replace").splitlines()[-40:]
            sys.exit("\n".join([*lines, "", f"Failed: {shlex.join(map(str, command))[:500]}"]))

    @cached_property
    def emsdk(self) -> Path:
        url = f"{GITHUB}/emscripten-core/emsdk/archive/refs/tags/{EMSDK}.tar.gz"
        folder = self.fetch(f"emsdk-{EMSDK}", EMSDK_SHA, url)
        if not (folder / "upstream" / "emscripten" / "emcc").exists():
            print("Installing Emscripten", flush=True)
            for step in ("install", "activate"):
                with (self.work / "emsdk.log").open("w") as output:
                    subprocess.run([folder / "emsdk", step, EMSDK], stdout=output, check=True)
        return folder

    @cached_property
    def environment(self) -> dict[str, str]:
        upstream = self.emsdk / "upstream"
        path = [upstream / "emscripten", upstream / "bin", os.environ["PATH"]]
        return {
            **os.environ,
            "PATH": os.pathsep.join(map(str, path)),
            "EMSDK": str(self.emsdk),
            "EM_CONFIG": str(self.emsdk / ".emscripten"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def cached(self, name: str, key: Iterable[bytes | str], build: Callable[[Path], None]) -> Path:
        """The folder that ``build`` fills. ``key`` is everything that it depends on."""
        digest = hashlib.sha256(EMSDK.encode())
        for part in key:
            data = part.encode("utf-8", "surrogateescape") if isinstance(part, str) else part
            digest.update(len(data).to_bytes(8) + data)
        folder = self.work / f"{name}-{digest.hexdigest()[:12]}"
        if (folder / ".built").exists():
            return folder
        with self._alone(folder.name):
            if not (folder / ".built").exists():
                print(f"Building {name}", flush=True)
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir()
                build(folder)
                (folder / ".built").touch()
        return folder

    @contextmanager
    def _alone(self, name: str) -> Iterator[None]:
        """Wait until no other build that shares this folder makes the same thing."""
        with (self.work / f"{name}.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def compile(self, name: str, flags: list[str], sources: list[Path], root: Path) -> Path:
        """One archive with all ``sources``. ``root`` has every file they include."""
        flags = [*COMMON, *flags]
        headers = sorted(path for path in root.rglob("*.h"))
        relative = [str(path.relative_to(root)) for path in [*sources, *headers]]
        key = [*flags, *relative, *(path.read_bytes() for path in [*sources, *headers])]

        def build(folder: Path) -> None:
            def one(item: tuple[int, Path]) -> Path:
                number, source = item
                target = folder / f"{number}-{source.stem}.o"
                self.run("emcc", *flags, "-c", source, "-o", target, log=f"{name}-{number}")
                return target

            with ThreadPoolExecutor(self.jobs) as pool:
                objects = list(pool.map(one, enumerate(sources)))
            self.run("emar", "rcs", folder / "lib.a", *objects, log=f"{name}-ar")

        return self.cached(name, key, build) / "lib.a"


    def merge(self, target: Path, parts: list[str | Path], keep: str = "PyInit_") -> Path:
        """One object with all of an extension module, like the shared library that it
        normally is: nobody else can see anything in it but its start function."""
        flags = [*COMMON, "-O3", "-fwasm-exceptions"]
        self.run("emcc", "-r", *flags, *parts, "-o", target, log=f"merge-{target.stem[-60:]}")
        target.write_bytes(close(target.read_bytes(), keep))
        return target

    def renames(self, prefix: str, archive: Path) -> Path:
        """A header that gives everything in a library other names.

        Two packages can have the same library with other settings. Normally each
        keeps its own, but the linker would take the first one for both.
        """
        text = archive.read_bytes()

        def build(folder: Path) -> None:
            self.run("llvm-nm", "--defined-only", "--extern-only", "--just-symbol-name", archive, log=f"{prefix}-names")
            lines = (self.work / f"{prefix}-names.log").read_text().split("\n")
            names = sorted({line for line in lines if line.isidentifier()})
            (folder / "names.h").write_text("".join(f"#define {name} {prefix}_{name}\n" for name in names))

        return self.cached(f"{prefix}-names", [text], build) / "names.h"


def _without_top_folder(files: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = []
    for member in files:
        _, _, member.name = member.name.partition("/")
        if member.islnk():
            member.linkname = member.linkname.partition("/")[2]
        if member.name:
            members.append(member)
    return members
