"""Bubblewrap sandbox for hosts without Docker.

The config value `bwrap:sha256:<hex>` pins a spec: bubblewrap version, the
host Python binary and the ImageMagick 7 portable binary, each by SHA-256.
The interpreter runs with no network, all namespaces unshared, every
capability dropped, UID/GID 65534, a read-only /usr, a 32 MB noexec /tmp and
only the current item's images, read-only, under /input.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .common import require

BWRAP_VERSION = "0.12.0"
# ImageMagick 7.1.2-38 portable Q16 linux-x64 (glibc). The release asset
# ImageMagick-7.1.2-38-portable-Q16-linux-x64.tar.xz has GitHub digest
# sha256:078e637e979648c10bcfc59efe3d45fec8ee3322bfd83cb688a7d988b68eb7a1.
MAGICK_VERSION = "7.1.2-38"
MAGICK_ARCHIVE_SHA256 = "078e637e979648c10bcfc59efe3d45fec8ee3322bfd83cb688a7d988b68eb7a1"
MAGICK_SHA256 = "af968adf0b27c750d6994579adc29fa31a10f980cc6dbdf49a9a9adba9ddb8f9"
PREFIX = "bwrap:sha256:"


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def bwrap_binary():
    path = shutil.which("bwrap", path=os.defpath + ":/usr/local/bin")
    require(path, "bwrap not installed")
    out = subprocess.run([path, "--version"], stdout=subprocess.PIPE, check=True, timeout=10).stdout.decode()
    require(out.split()[-1] == BWRAP_VERSION, "bwrap version drift")
    return path


def python_binary():
    path = os.path.realpath(shutil.which("python3", path=os.defpath) or "")
    require(path.startswith("/usr/"), "sandbox python must live under /usr")
    return path


def magick_binary():
    """Pinned ImageMagick 7. WAVE1_MAGICK points at the extracted portable binary."""
    path = os.environ.get("WAVE1_MAGICK")
    require(path and os.path.isfile(path), "WAVE1_MAGICK not set")
    require(file_sha256(path) == MAGICK_SHA256, "ImageMagick checksum mismatch")
    return path


def spec():
    py = python_binary()
    return {"bwrap": BWRAP_VERSION, "python": py, "python_sha256": file_sha256(py),
            "magick": MAGICK_VERSION, "magick_sha256": MAGICK_SHA256}


def spec_id(value=None):
    raw = json.dumps(value or spec(), sort_keys=True, separators=(",", ":")).encode()
    return PREFIX + hashlib.sha256(raw).hexdigest()


def is_bwrap(value):
    return isinstance(value, str) and re.fullmatch(re.escape(PREFIX) + "[0-9a-f]{64}", value) is not None


def command(bwrap, python, inputs):
    return [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--uid", "65534", "--gid", "65534", "--ro-bind", "/usr", "/usr",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--symlink", "usr/bin", "/bin", "--proc", "/proc", "--dev", "/dev",
            "--size", str(32 * 1024 * 1024), "--perms", "1777", "--tmpfs", "/tmp",
            "--ro-bind", inputs, "/input", "--chdir", "/tmp", "--clearenv",
            "--setenv", "PATH", "/usr/bin", "--setenv", "HOME", "/tmp",
            "/bin/sh", "-c",
            "ulimit -v 1048576; ulimit -f 32768; timeout -k 1 25 %s -I - 2>&1 | head -c 16000" % python]


def run(pinned, paths, code):
    require(is_bwrap(pinned) and pinned == spec_id(), "sandbox spec drift")
    require(isinstance(code, str) and len(code) <= 64000)
    bwrap, python = bwrap_binary(), python_binary()
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o755)
        for i, path in enumerate(paths):
            target = Path(tmp) / ("image%d" % i)
            shutil.copyfile(path, target)
            target.chmod(0o444)
        result = subprocess.run(command(bwrap, python, tmp), input=code.encode(), timeout=35,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
                                env={"PATH": os.defpath})
        return result.stdout.decode(errors="replace")


if __name__ == "__main__":
    print(spec_id())
