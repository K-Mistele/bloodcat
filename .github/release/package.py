"""Gate release tags and pack or unpack the three files shipped on each platform."""

import re
import shutil
import sys
import tarfile
from pathlib import Path

FILES = {"bloodcat": 0o755, "LICENSE": 0o644, "README.md": 0o644}


def version(manifest, ref):
    versions = re.findall(r'^\s*version:\s*"(\d+\.\d+\.\d+)"\s*$', manifest, re.MULTILINE)
    tools = re.findall(r'^\s*toolchain:\s*"([^"]+)"\s*$', manifest, re.MULTILINE)
    if len(versions) != 1 or tools != ["0.0.29"]:
        raise ValueError("Expected one package version and the pinned Blood 0.0.29 toolchain")
    tag = "v" + versions[0]
    if ref.startswith("refs/tags/") and ref != "refs/tags/" + tag:
        raise ValueError(f"Tag must match package.blood: {tag}")
    return tag


def archive(root, target):
    with tarfile.open(target, "x:gz") as tar:
        for name, mode in FILES.items():
            with (root / name).open("rb") as source:
                entry = tarfile.TarInfo(name)
                entry.size = (root / name).stat().st_size
                entry.mode = mode
                tar.addfile(entry, source)


def extract(path, directory):
    directory.mkdir()
    with tarfile.open(path, "r:gz") as tar:
        entries = tar.getmembers()
        if sorted(item.name for item in entries) != sorted(FILES) or not all(item.isfile() for item in entries):
            raise ValueError("Expected only bloodcat, LICENSE and README.md as regular files")
        for entry in entries:
            output = directory / entry.name
            with tar.extractfile(entry) as source, output.open("xb") as target:
                shutil.copyfileobj(source, target)
            output.chmod(entry.mode & 0o777)


if __name__ == "__main__":
    command, arg, *args = sys.argv[1:]
    if command == "version":
        print(version(Path("package.blood").read_text(), arg))
    elif command == "pack":
        archive(Path.cwd(), Path(arg))
    elif command == "unpack":
        extract(Path(arg), Path(args[0]))
    else:
        raise SystemExit("Expected version, pack or unpack")
