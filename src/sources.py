"""Git source discovery without checking candidate revisions out."""
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from model import Error, File, NAME, digest, parse_module, table, working_modules


def git(path, *args, quiet=False):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(
        ["git", "-C", str(path), *args], env=env, capture_output=True, timeout=90,
    )
    if result.returncode:
        if quiet:
            return None
        # Remote errors can include credentials or internal endpoints.
        raise Error(f"Git {args[0]} failed in {path} (exit {result.returncode})")
    return result.stdout


def declarations(repo):
    sources = {}
    for filename in ("sources.toml", "sources.local.toml"):
        path = repo / filename
        if not path.exists():
            continue
        data = table(tomllib.loads(path.read_text()), "sources").get("sources", {})
        if not isinstance(data, dict):
            raise Error(f"{filename}: expected a sources table")
        for name, spec in data.items():
            if not re.fullmatch(NAME, name):
                raise Error(f"Invalid source name: {name}")
            spec = table(spec, "url path ref optional")
            old = dict(sources.get(name, {}))
            if "path" in spec:
                old.pop("url", None)
                if "ref" not in spec:
                    old.pop("ref", None)
            if "url" in spec:
                old.pop("path", None)
            sources[name] = old | spec
    for name, spec in sources.items():
        if ("url" in spec) == ("path" in spec):
            raise Error(f"Source {name} needs exactly one of path or url")
        for key in ("url", "path", "ref"):
            if key in spec and (not isinstance(spec[key], str) or not spec[key]
                                or spec[key].startswith("-") or any(ord(c) < 32 for c in spec[key])):
                raise Error(f"Invalid {key} for source {name}")
        if type(spec.get("optional", False)) is not bool:
            raise Error(f"Invalid optional flag for source {name}")
        if "url" in spec and ("::" in spec["url"] or "://" in spec["url"]
                              and not spec["url"].startswith(("https://", "ssh://", "file://"))):
            raise Error(f"Unsupported Git transport for {name}")
    return sources


def committed_modules(path, revision, source):
    groups = {}
    listing = git(path, "ls-tree", "-rz", revision, "--", "modules")
    for record in listing.split(b"\0"):
        if not record:
            continue
        header, filename = record.split(b"\t", 1)
        mode, kind, oid = header.decode().split()
        parts = filename.decode().split("/", 2)
        if len(parts) != 3 or not re.fullmatch(NAME, parts[1]):
            if parts == ["modules"] or (len(parts) == 2 and mode == "120000"):
                raise Error(f"{source}: modules and module directories must be real directories")
            continue
        name, relative = parts[1:]
        if relative == "module.toml" or relative.split("/")[0] in {"rootfs", "homefs", "actions"}:
            groups.setdefault(name, {})[relative] = (mode, kind, oid)
    result = {}
    for name, items in groups.items():
        if "module.toml" not in items:
            continue
        identifier = f"{source}:{name}"
        mode, _, oid = items.pop("module.toml")
        if mode not in {"100644", "100755"}:
            raise Error(f"{identifier}: manifest must be a regular file")
        manifest = git(path, "cat-file", "blob", oid)
        files = {}
        for filename, (mode, kind, oid) in items.items():
            if "/" not in filename or kind != "blob":
                raise Error(f"{identifier}: invalid payload entry {filename}")
            data = git(path, "cat-file", "blob", oid)
            files[filename] = (File(0o777, target=data.decode()) if mode == "120000"
                               else File(int(mode, 8) & 0o777, data))
        result[identifier] = parse_module(identifier, manifest, files)
    return result


def prepare_remote_cache(repo, path, url, ref, candidate):
    initialized = (path / "HEAD").exists()
    if initialized and git(path, "rev-parse", "--verify", candidate, quiet=True):
        return

    # Discover the object format before initializing an empty cache. A SHA-1
    # repository cannot fetch from a SHA-256 remote, or vice versa.
    refs = git(repo, "ls-remote", "--", url, ref).split()
    if refs:
        oid = refs[0]
    elif re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", ref):
        # A pinned object ID need not be advertised as a named ref.
        oid = ref.encode()
    else:
        raise Error(f"Remote source does not advertise ref {ref}")
    object_format = {40: "sha1", 64: "sha256"}.get(len(oid))
    if object_format is None:
        raise Error("Unsupported Git object format advertised by source")
    if initialized:
        if git(path, "rev-parse", "--show-object-format").decode().strip() == object_format:
            return
        if git(path, "for-each-ref"):
            raise Error("Source object format differs from the populated Git cache")
        backup = Path(tempfile.mkdtemp(prefix=path.name + "-old-", dir=path.parent))
        path.rename(backup / "repository")
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "--bare", f"--object-format={object_format}")


class Sources:
    def __init__(self, repo, cache):
        self.repo = repo
        self.cache = cache / "sources"
        self.specs = declarations(repo)

    def location(self, name):
        spec = self.specs[name]
        if "path" in spec:
            return (self.repo / spec["path"]).resolve()
        return self.cache / f"{name}-{digest([spec['url'], spec.get('ref', 'HEAD')])[:16]}"

    def revision(self, name, fetch):
        spec, path = self.specs[name], self.location(name)
        candidate = "refs/home-manager/candidate"
        if "url" in spec:
            if fetch:
                ref = spec.get("ref", "HEAD")
                if not re.fullmatch(r"[a-zA-Z0-9_./-]+", ref):
                    raise Error(f"Invalid source ref: {name}")
                url = spec["url"]
                if ":" not in url:
                    url = str((self.repo / url).resolve())
                prepare_remote_cache(self.repo, path, url, ref, candidate)
                git(path, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", "--refmap=", "--",
                    url, f"+{ref}:{candidate}")
            if not (path / "HEAD").exists():
                return None
            raw = git(path, "rev-parse", "--verify", candidate + "^{commit}", quiet=True)
            return raw.decode().strip() if raw else None

        if not path.is_dir():
            raise Error(f"Source {name} is unavailable")
        branch = git(path, "symbolic-ref", "--quiet", "--short", "HEAD", quiet=True)
        branch = branch.decode().strip() if branch else None
        remote = git(path, "config", "--get", f"branch.{branch}.remote", quiet=True) if branch else None
        merge = git(path, "config", "--get", f"branch.{branch}.merge", quiet=True) if branch else None
        ref = spec.get("ref", "HEAD")
        if remote and merge and remote.strip() != b".":
            ref = spec.get("ref", merge.decode().strip())
            if not re.fullmatch(r"[a-zA-Z0-9_./-]+", ref):
                raise Error(f"Invalid source ref: {name}")
            slot = candidate + "-" + digest([remote.decode(), ref])[:16]
            if fetch:
                git(path, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", "--refmap=", "--",
                    remote.decode().strip(), f"+{ref}:{slot}")
            if git(path, "rev-parse", "--verify", slot, quiet=True):
                ref = slot
            elif "ref" not in spec:
                ref = "HEAD"
        raw = git(path, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}", quiet=True)
        return raw.decode().strip() if raw else None

    def load(self, candidates=False, fetch=False):
        modules, unavailable = {}, set()
        for name, spec in sorted(self.specs.items()):
            path = self.location(name)
            try:
                if "path" in spec and not candidates:
                    if not path.is_dir():
                        raise Error(f"Source {name} is unavailable")
                    revision = None
                else:
                    revision = self.revision(name, fetch)
                    if revision is None:
                        if "path" in spec and not self._has_head(path):
                            # An initial checkout with no commits has no update candidate.
                            unavailable.add(name)
                            continue
                        raise Error(f"Source {name} has no candidate; run source fetch {name}")
            except (Error, subprocess.TimeoutExpired) as exc:
                if not spec.get("optional", False):
                    raise
                print(f"{exc}; retaining installed modules from {name}", file=sys.stderr)
                unavailable.add(name)
                continue
            modules.update(committed_modules(path, revision, name) if revision else working_modules(path, name))
        return modules, unavailable

    @staticmethod
    def _has_head(path):
        return bool(git(path, "rev-parse", "--verify", "HEAD", quiet=True))
