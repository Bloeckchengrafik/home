"""Private state, user snapshots, and recovery of interrupted link changes."""
import fcntl
import json
import os
import stat
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from model import Error, relative


def xdg(home, variable, default):
    path = Path(os.environ.get(variable, ""))
    return path if path.is_absolute() else home / default


def private(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.getuid() or metadata.st_mode & 0o077:
        raise Error(f"Expected a private directory owned by the current user: {path}")
    return path


class State:
    def __init__(self, path):
        self.path = private(path)
        self.file = path / "installation.json"

    @contextmanager
    def locked(self):
        with (self.path / "lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Error("Another home operation is running") from exc
            self.data = self.read()
            yield self.data

    def read(self):
        if self.file.exists():
            data = json.loads(self.file.read_text())
            if data.get("schema") != 1:
                raise Error("Unsupported installation state schema")
            return data
        return {
            "schema": 1, "user": {"roots": [], "records": {}},
            "system": {"roots": [], "records": {}}, "links": {}, "counter": 0,
        }

    def save(self):
        with tempfile.NamedTemporaryFile(mode="w", dir=self.path, delete=False) as out:
            json.dump(self.data, out, sort_keys=True, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
            tmp = Path(out.name)
        tmp.replace(self.file)


class UserDeployment:
    def __init__(self, home, state, data, checkouts=()):
        self.home = home.resolve()
        self.state = state
        self.data = data
        self.checkouts = tuple(path.resolve() for path in checkouts if path.resolve() != self.home)

    def destination(self, name):
        path = self.home / relative(name)
        for parent in path.parents:
            if parent == self.home:
                break
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise Error(f"Unsafe home parent: {parent}")
        for directory in self.checkouts:
            if path == directory or directory in path.parents or path in directory.parents:
                raise Error(f"Destination overlaps a source checkout: {path}")
        # Payloads must not tamper with the manager's own files.
        for directory in (self.state.path, self.data, xdg(self.home, "XDG_CACHE_HOME", ".cache") / "personal-home"):
            directory = directory.resolve()
            if path == directory or directory in path.parents or path in directory.parents:
                raise Error(f"Destination overlaps manager storage: {path}")
        return path

    @staticmethod
    def owned(path, target):
        return bool(target and path.is_symlink() and os.readlink(path) == target)

    def verify(self, desired, adopt):
        for name in sorted(set(desired) | set(self.state.data["links"])):
            if name not in desired:
                continue
            path = self.destination(name)
            old = self.state.data["links"].get(name, {}).get("target")
            if os.path.lexists(path) and not self.owned(path, old):
                mode = path.lstat().st_mode
                if not adopt or not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                    raise Error(f"Unmanaged home destination: {path} (use --adopt for files)")

    def snapshot_path(self, module, fingerprint):
        return self.data / "snapshots" / module.id / fingerprint

    def snapshot(self, module, fingerprint):
        private(self.data)
        dest = self.snapshot_path(module, fingerprint)
        if dest.exists():
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            root = Path(tmp) / "tree"
            root.mkdir()
            for name, entry in module.home.items():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if entry.target is not None:
                    target.symlink_to(entry.target)
                else:
                    target.write_bytes(entry.data)
                    target.chmod(entry.mode)
            root.rename(dest)
        return dest

    def recover(self):
        data = self.state.data
        pending = data.get("link_pending")
        if not pending:
            return
        name, before, after = (pending[key] for key in ("path", "before", "after"))
        path = self.destination(name)
        old = before and before["target"]
        new = after and after["target"]
        backup = Path(pending["backup"]) if pending.get("backup") else None
        if new and self.owned(path, new):
            data["links"][name] = after
        elif new:
            if backup and not os.path.lexists(backup):
                if not os.path.lexists(path) or self.identity(path) != pending["identity"]:
                    raise Error(f"Adoption interrupted and destination changed: {path}")
                backup.parent.mkdir(parents=True, exist_ok=True)
                # Same filesystem: retain the original inode, mode and symlink text.
                path.rename(backup)
            if os.path.lexists(path) and not self.owned(path, old):
                raise Error(f"User link changed during deployment: {path}")
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.owned(path, old):
                with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                    link = Path(tmp) / "link"
                    link.symlink_to(new)
                    link.replace(path)
            else:
                path.symlink_to(new)
            data["links"][name] = after
        else:
            if self.owned(path, old):
                path.unlink()
            data["links"].pop(name, None)
        del data["link_pending"]
        self.state.save()

    @staticmethod
    def identity(path):
        status = path.lstat()
        return [status.st_dev, status.st_ino, status.st_mode, status.st_ctime_ns]

    def apply(self, desired, adopt):
        data = self.state.data
        for name in sorted(set(data["links"]) | set(desired)):
            before = data["links"].get(name)
            after = desired.get(name)
            try:
                path = self.destination(name)
            except Error:
                if after:
                    raise
                # A replaced parent is no longer a safe path to an owned link.
                data["links"].pop(name, None)
                self.state.save()
                continue
            if after == before and self.owned(path, after and after["target"]):
                continue
            pending = {"path": name, "before": before, "after": after}
            if after and os.path.lexists(path) and not self.owned(path, before and before["target"]):
                if not adopt or not (path.is_symlink() or path.is_file()):
                    raise Error(f"Unmanaged home destination: {path}")
                # Keep backups beside the adopted file to avoid cross-device moves.
                pending["backup"] = str(path.with_name(f".{path.name}.home-backup-{uuid.uuid4().hex}"))
                pending["identity"] = self.identity(path)
            data["link_pending"] = pending
            self.state.save()
            self.recover()
            if "backup" in pending:
                print(f"Backed up {path} to {pending['backup']}")
