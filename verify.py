"""Verify the Airony installation tree offline on Linux, without importing project code."""
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).absolute().parent
MANIFEST = "SHA256SUMS"
EXECUTABLES = frozenset(('deploy/activate-runtime.py', 'deploy/assemble-runtime.py', 'deploy/configure-webui.py', 'deploy/install-runtime.py', 'deploy/install.py', 'deploy/model-acquisition.py', 'deploy/model-integration.py', 'deploy/plan-deployment.py', 'deploy/preflight.py', 'deploy/prepare-host.sh', 'deploy/prepare-images.py', 'deploy/register-model.py', 'deploy/validate-functional.py'))
SUBLISTS = ("config/reference-v4", "deploy", "docs")


class Invalid(Exception):
    pass


def require(value, message):
    if not value:
        raise Invalid(message)


def read_tree(folder, relative=""):
    result = {}
    for entry in os.scandir(folder):
        path = relative + entry.name
        if path == ".git" and entry.is_dir(follow_symlinks=False):
            continue
        info = entry.stat(follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            result.update(read_tree(entry.path, path + "/"))
            continue
        require(stat.S_ISREG(info.st_mode), "symlink or special file")
        require(info.st_nlink == 1, "hard-linked file")
        require(bool(info.st_mode & 0o111) == (path in EXECUTABLES),
                "unexpected executable flag on " + ascii(path))
        result[path] = Path(entry.path)
    return result


def entries(raw, prefix=""):
    result = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(rb"([a-fA-F0-9]{64}) [ *](.+)", line)
        require(match, "malformed checksum entry in " + prefix + MANIFEST)
        name = match[2].decode("utf-8").removeprefix("./")
        require(not set(name.split("/")) & {"", "..", "."}, "invalid relative path")
        path = prefix + name
        require(path not in result, "duplicate entry in " + prefix + MANIFEST)
        result[path] = match[1].decode().lower()
    require(result, "empty checksum list")
    return result


def verify():
    files = read_tree(ROOT)
    require(MANIFEST in files, "missing " + MANIFEST)
    raw = files.pop(MANIFEST).read_bytes()
    expected = entries(raw)
    require("verify.py" in expected, "verifier missing from checksum list")
    require(set(expected) == set(files),
            "inventory mismatch (missing %d, extra %d)" %
            (len(expected.keys() - files.keys()), len(files.keys() - expected.keys())))
    require(EXECUTABLES <= files.keys(), "missing executable")
    for name, path in sorted(files.items()):
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        require(actual == expected[name], "SHA-256 mismatch in " + ascii(name))
    count = 0
    for folder in SUBLISTS:
        prefix = folder + "/"
        name = prefix + MANIFEST
        require(name in files, "missing " + name)
        for child, digest in entries(files[name].read_bytes(), prefix).items():
            require(child != name and expected.get(child) == digest,
                    "inconsistent checksum list in " + folder)
            count += 1
    print("Root SHA256SUMS digest", hashlib.sha256(raw).hexdigest())
    print("PASS: %d files and %d nested checksums verified." % (len(files), count))


if __name__ == "__main__":
    try:
        verify()
    except Invalid as exc:
        sys.exit("STOP: " + str(exc))
    except (OSError, UnicodeError) as exc:
        sys.exit("STOP: cannot read package (" + type(exc).__name__ + ")")
