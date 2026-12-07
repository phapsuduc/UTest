"""Print the packages of requirements.txt that are missing or too old.

Usage: python check_deps.py <requirements.txt>   (run with the venv interpreter)
Exit code: 0 = all present, 1 = something missing (one line per package on stdout).
"""
import sys
from importlib.metadata import PackageNotFoundError, version

try:
    from packaging.requirements import Requirement
except ImportError:     # not installed: use the copy vendored in pip
    from pip._vendor.packaging.requirements import Requirement


def main(path: str) -> int:
    missing = []
    with open(path, encoding="utf-8-sig") as handle:
        for line in handle:
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            requirement = Requirement(line)
            if requirement.marker and not requirement.marker.evaluate():
                continue
            try:
                installed = version(requirement.name)
            except PackageNotFoundError:
                missing.append(f"{requirement.name}{requirement.specifier}: chưa cài")
                continue
            if not requirement.specifier.contains(installed, prereleases=True):
                missing.append(f"{requirement.name}{requirement.specifier}: đang là {installed}")
    for item in missing:
        print(item)
    return 1 if missing else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: check_deps.py <requirements.txt>")
    sys.exit(main(sys.argv[1]))
