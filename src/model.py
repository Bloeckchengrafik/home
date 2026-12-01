"""Module schema, payloads, and graph validation."""
import hashlib
import json
import os
import posixpath
import re
import stat
import tomllib
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

NAME = r"[a-z0-9][a-z0-9-]{0,62}"
IDENT = rf"(?:{NAME}:)?{NAME}"
PACKAGE = r"[a-zA-Z0-9][a-zA-Z0-9+._-]*"
FAMILIES = ("arch", "fedora", "debian")


class Error(Exception):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def table(value, keys):
    if not isinstance(value, dict) or set(value) - set(keys.split()):
        raise Error(f"Expected a table with keys: {keys}")
    return value


def strings(value, pattern=None):
    if not isinstance(value, list) or any(
        not isinstance(x, str) or (pattern and not re.fullmatch(pattern, x))
        for x in value
    ):
        raise Error("Invalid manifest list")
    return tuple(sorted(set(value)))


def relative(path):
    if (
        not path or any(p in ("", ".", "..") for p in path.split("/"))
        or any(ord(c) < 32 or ord(c) == 127 for c in path)
    ):
        raise Error(f"Unsafe relative path: {path!r}")
    return path


@dataclass(frozen=True)
class File:
    mode: int
    data: bytes = b""
    target: str | None = None

    def signature(self):
        return [self.mode, self.target, hashlib.sha256(self.data).hexdigest()]


@dataclass
class Module:
    id: str
    description: str
    dependencies: tuple
    extends: tuple
    packages: dict
    root: dict
    home: dict
    configs: tuple
    actions: dict

    def fingerprint(self, scope, family=None, dependencies=(), native=()):
        files = self.root if scope == "system" else self.home
        metadata = [family, native, self.configs] if scope == "system" else []
        return digest([
            self.id, self.description, dependencies, self.extends, metadata,
            {p: f.signature() for p, f in files.items()},
        ])


def parse_module(identifier, manifest, entries):
    try:
        data = table(tomllib.loads(manifest.decode()), "module depends extends files actions")
        meta = table(data.get("module", {}), "description")
        description = meta.get("description", "")
        if not isinstance(description, str) or any(ord(c) < 32 for c in description):
            raise Error("Description must be a single line")
        depends = table(data.get("depends", {}), "modules packages")
        packages = table(depends.get("packages", {}), "common arch fedora debian")
        packages = {key: strings(value, PACKAGE) for key, value in packages.items()}
        if any(p.lower().startswith("personal-home-") for ps in packages.values() for p in ps):
            raise Error("Use module dependencies for managed packages")
        extends = table(data.get("extends", {}), "modules")
        metadata = table(data.get("files", {}), "config mode")
        configs = strings(metadata.get("config", []))
        modes = metadata.get("mode", {})
        if not isinstance(modes, dict):
            raise Error("[files.mode] must be a table")
        for path, mode in modes.items():
            if (path not in entries or entries[path].target is not None
                    or not path.startswith(("rootfs/", "homefs/"))
                    or not isinstance(mode, str) or not re.fullmatch(r"0[0-7]{3}", mode)):
                raise Error(f"Invalid file mode declaration: {path}")
        trees = {"rootfs": {}, "homefs": {}}
        for path, entry in sorted(entries.items()):
            tree, _, name = path.partition("/")
            if tree not in trees:
                continue
            relative(name)
            if tree == "rootfs" and (
                name.split("/")[0] not in {"etc", "usr", "opt", "var"}
                or name in {"etc", "usr", "opt", "var"}
                or not re.fullmatch(r"[a-zA-Z0-9._+/@-]+", name)
            ):
                raise Error(f"Unsupported system destination: /{name}")
            if path in modes and not (entry.mode & 0o7000):
                entry = replace(entry, mode=int(modes[path], 8))
            if entry.mode & 0o7000 or (tree == "rootfs" and not entry.mode):
                raise Error(f"Unsupported permission bits: {path}")
            if entry.target is not None:
                target = entry.target
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
                if (not target or target.startswith("/") or resolved in (".", "..")
                        or resolved.startswith("../") or any(ord(c) < 32 for c in target)
                        or (tree == "rootfs" and not re.fullmatch(r"[a-zA-Z0-9._+/@-]+", target))):
                    raise Error(f"Unsafe symlink target for {path}")
            trees[tree][name] = entry
        for tree in trees.values():
            # Restrict links to regular payload files. No directory links or chains.
            for path, entry in tree.items():
                if entry.target is not None:
                    target = tree.get(posixpath.normpath(posixpath.join(posixpath.dirname(path), entry.target)))
                    if target is None or target.target is not None:
                        raise Error(f"Symlink must target a regular file in its own payload: {path}")
        for path in configs:
            if path not in trees["rootfs"] or trees["rootfs"][path].target is not None:
                raise Error(f"Configuration file must be a regular rootfs file: {path}")
        declarations = data.get("actions", {})
        if not isinstance(declarations, dict):
            raise Error("[actions] must be a table")
        actions = {}
        for name, label in sorted(declarations.items()):
            if (not re.fullmatch(NAME, name) or not isinstance(label, str)
                    or not label.strip() or any(not c.isprintable() for c in label)):
                raise Error("Actions need a valid name and single-line description")
            script = entries.get(f"actions/{name}")
            if (script is None or script.target is not None or not script.mode & 0o100
                    or script.mode & 0o7000 or not script.data.startswith(b"#!")):
                raise Error(f"Action {name} needs an executable script with a shebang at actions/{name}")
            actions[name] = (label, script.data)
        return Module(identifier, description, strings(depends.get("modules", []), IDENT),
                      strings(extends.get("modules", []), IDENT), packages,
                      trees["rootfs"], trees["homefs"], configs, actions)
    except (ValueError, Error) as exc:
        raise Error(f"{identifier}: {exc}") from exc


def working_modules(root, source):
    directory = root / "modules"
    if directory.is_symlink():
        raise Error(f"{source}: modules must be a real directory")
    if not directory.is_dir():
        return {}
    result = {}
    for folder in sorted(directory.iterdir()):
        if not re.fullmatch(NAME, folder.name):
            continue
        if folder.is_symlink():
            raise Error(f"Symlink module directory: {folder}")
        manifest = folder / "module.toml"
        if not manifest.exists() and not manifest.is_symlink():
            continue
        if not stat.S_ISREG(manifest.lstat().st_mode):
            raise Error(f"Manifest must be a regular file: {manifest}")
        entries = {}
        for tree in ("rootfs", "homefs", "actions"):
            base = folder / tree
            if base.is_symlink() or (base.exists() and not base.is_dir()):
                raise Error(f"Payload must be a real directory: {base}")
            if not base.exists():
                continue
            pending = [base]
            while pending:
                for path in pending.pop().iterdir():
                    mode = path.lstat().st_mode
                    if stat.S_ISDIR(mode):
                        pending.append(path)
                        continue
                    if stat.S_ISLNK(mode):
                        entry = File(0o777, target=os.readlink(path))
                    elif stat.S_ISREG(mode):
                        entry = File(stat.S_IMODE(mode), path.read_bytes())
                    else:
                        raise Error(f"Unsupported payload file: {path}")
                    entries[path.relative_to(folder).as_posix()] = entry
        key = f"{source}:{folder.name}"
        result[key] = parse_module(key, manifest.read_bytes(), entries)
    return result


def qualify(name, identifiers):
    matches = sorted(key for key in identifiers if key == name or (
        ":" not in name and key.split(":", 1)[1] == name))
    if len(matches) != 1:
        raise Error(f"Module {name}: " + (f"ambiguous ({', '.join(matches)})" if matches else "not found"))
    return matches[0]


def ordered(roots, edges):
    done, stack, result = set(), [], []

    def visit(key):
        if key in stack:
            raise Error("Dependency cycle: " + " -> ".join([*stack, key]))
        if key in done:
            return
        stack.append(key)
        for dependency in sorted(edges(key)):
            visit(dependency)
        stack.pop()
        done.add(key)
        result.append(key)

    for key in sorted(roots):
        visit(key)
    return result


def claims(paths):
    owners = {}
    for key, names in paths.items():
        for path in names:
            relative(path)
            if path in owners:
                raise Error(f"Destination conflict at {path}: {owners[path]} and {key}")
            owners[path] = key
    for path in owners:
        for parent in PurePosixPath(path).parents:
            if parent.as_posix() in owners:
                raise Error(f"File/directory conflict: {parent} and {path}")
    return owners
