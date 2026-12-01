"""nFPM builds and narrowly scoped native package operations."""
import hashlib
import io
import json
import os
import platform
import re
import shlex
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

from model import Error

NFPM_VERSION = "2.49.0"
ARCHIVES = {
    "x86_64": "2afaa5ffb5e3493402e31e7c67a5a1fb42133e3f66fc315ca0051934125561c7",
    "arm64": "d4eee71839e92c68cbd3b101640bad32d2856fc551acae0635be9118e48c9d9c",
    "ppc64le": "ba75483867fc904eb848a83f129cace993c7eaf33d5bbd79438b68eaae358e5e",
    "s390x": "9b41304095e152d959c70c3194dd1d5d97c85a9c52a5c73f0c9437e43326a2b4",
}
FORMATS = {"arch": ("archlinux", ".pkg.tar.zst"), "fedora": ("rpm", ".rpm"),
           "debian": ("deb", ".deb")}
TOOLS = {"arch": "pacman", "fedora": "dnf", "debian": "apt-get"}


def distro(text=None):
    if text is None:
        text = Path("/etc/os-release").read_text()
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key in ("ID", "ID_LIKE"):
            values[key] = " ".join(shlex.split(value)).lower()
    for name in (values.get("ID", "") + " " + values.get("ID_LIKE", "")).split():
        for family, ids in {"arch": {"arch", "cachyos"}, "fedora": {"fedora"},
                            "debian": {"ubuntu", "debian"}}.items():
            if name in ids:
                return family
    raise Error("Unsupported Linux distribution; use --user-only")


def package_name(key):
    source, name = key.split(":")
    # Hyphens in either component cannot create a delimiter collision.
    return f"personal-home-{source}.{name}"


def version(previous=0, installed=None, now=None):
    floor = 0
    if installed:
        match = re.fullmatch(r"1\.0\.([0-9]+)-1", installed)
        if not match:
            raise Error(f"Unrecognized managed package version: {installed}")
        floor = int(match[1])
    number = max(previous + 1, floor + 1, int(time.time()) if now is None else now)
    return number, f"1.0.{number}"


def host_arch():
    return {"aarch64": "arm64", "amd64": "amd64", "x86_64": "amd64",
            "ppc64le": "ppc64le", "s390x": "s390x"}.get(platform.machine())


def config(module, family, release, deps, stage):
    arch = host_arch()
    if not arch:
        raise Error(f"Unsupported package architecture: {platform.machine()}")
    contents = []
    for index, (path, entry) in enumerate(sorted(module.root.items())):
        dest = "/" + path
        if entry.target is not None:
            contents.append({"src": entry.target, "dst": dest, "type": "symlink"})
            continue
        filename = stage / str(index)
        filename.write_bytes(entry.data)
        item = {"src": filename.name, "dst": dest, "file_info": {
            "mode": entry.mode, "owner": "root", "group": "root",
        }}
        if path in module.configs:
            item["type"] = "config|noreplace" if family == "fedora" else "config"
        contents.append(item)
    return {
        "name": package_name(module.id), "arch": arch, "version": release,
        "version_schema": "none", "release": "1", "disable_globbing": True,
        "maintainer": "Personal Environment", "description": "Personal environment module " + module.id,
        "depends": sorted(set(deps)), "contents": contents,
    }


def binary(cache):
    machine = {"aarch64": "arm64", "amd64": "x86_64"}.get(platform.machine(), platform.machine())
    checksum = ARCHIVES.get(machine)
    if checksum is None:
        raise Error(f"No pinned nFPM build for {machine}")
    dest = cache / "tools" / f"nfpm-{NFPM_VERSION}-{machine}"
    if dest.is_file():
        return dest
    archive = f"nfpm_{NFPM_VERSION}_Linux_{machine}.tar.gz"
    url = f"https://github.com/goreleaser/nfpm/releases/download/v{NFPM_VERSION}/{archive}"
    with urllib.request.urlopen(url, timeout=45) as response:
        payload = response.read(32 * 1024 * 1024)
    if hashlib.sha256(payload).hexdigest() != checksum:
        raise Error("nFPM download checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as tar:
        member = tar.getmember("nfpm")
        if not member.isfile():
            raise Error("Invalid nFPM binary in release asset")
        with tar.extractfile(member) as stream:
            data = stream.read()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
        out.write(data)
        temporary = Path(out.name)
    temporary.chmod(0o700)
    temporary.replace(dest)
    return dest


def build(cache, module, family, release, deps):
    packager, suffix = FORMATS[family]
    directory = cache / "packages" / family
    directory.mkdir(parents=True, exist_ok=True)
    artifact = directory / (f"{package_name(module.id)}-{release}-1" + suffix)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        stage = Path(tmp)
        spec = config(module, family, release, deps, stage)
        # JSON is a valid YAML document. Avoid an external serializer.
        (stage / "nfpm.yaml").write_text(json.dumps(spec))
        output = stage / artifact.name
        subprocess.run([str(binary(cache)), "package", "--config", "nfpm.yaml",
                        "--packager", packager, "--target", str(output)], cwd=stage, check=True)
        output.chmod(0o600)
        output.replace(artifact)
    return artifact


def query(family, key):
    name = package_name(key)
    commands = {
        "arch": ["pacman", "-Q", "--", name],
        "fedora": ["rpm", "-q", "--qf", "%{VERSION}-%{RELEASE}", "--", name],
        "debian": ["dpkg-query", "-W", "-f=${Status}\t${Version}", "--", name],
    }
    result = subprocess.run(commands[family], capture_output=True, text=True,
                            env=dict(os.environ, LC_ALL="C"))
    if result.returncode == 1:
        return None
    result.check_returncode()
    value = result.stdout.strip()
    if family == "debian":
        status, _, value = value.partition("\t")
        if not value or status.endswith(("not-installed", "config-files")):
            return None
        if status != "install ok installed" and status != "hold ok installed":
            return "partial:" + value
    if family == "arch":
        return value.split()[1]
    return value


def preflight(family, key, paths, known, configs=()):
    name = package_name(key)
    for relative in paths:
        path = Path("/") / relative
        if path.is_dir() and not path.is_symlink():
            raise Error(f"System destination is a directory: {path}")
        for parent in path.parents:
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise Error(f"Unsafe system parent: {parent}")
        if family == "debian":
            cmd = ["dpkg-query", "-S", "--", str(path)]
        elif family == "arch":
            cmd = ["pacman", "-Qqo", "--", str(path)]
        else:
            cmd = ["rpm", "-qf", "--qf", "%{NAME}\\n", "--", str(path)]
        probe = subprocess.run(cmd, capture_output=True, text=True)
        if probe.returncode not in (0, 1):
            probe.check_returncode()
        owners = set()
        if probe.returncode == 0:
            if family == "debian":
                for line in probe.stdout.splitlines():
                    owners.update(owner.split(":")[0] for owner in line.split(": ", 1)[0].split(", "))
            else:
                owners.update(probe.stdout.split())
        # APT remove retains registered conffiles for a later reinstall.
        retained_config = family == "debian" and relative in configs
        if owners - {name} or (os.path.lexists(path) and (
            owners != {name} or not (known or retained_config)
        )):
            raise Error(f"System destination already exists or belongs to another package: {path}")


def install(family, artifacts):
    commands = {
        "arch": ["pacman", "-U", "--"],
        "fedora": ["dnf", "install", "--"],
        "debian": ["apt-get", "--no-remove", "install", "--"],
    }
    subprocess.run(["sudo", *commands[family], *map(str, artifacts)], check=True)


def remove(family, keys):
    commands = {
        "arch": ["pacman", "-R", "--"],
        "fedora": ["dnf", "--setopt=clean_requirements_on_remove=False", "remove", "--"],
        "debian": ["apt-get", "-o", "APT::Get::AutomaticRemove=false", "remove", "--"],
    }
    subprocess.run(["sudo", *commands[family], *map(package_name, keys)], check=True)
