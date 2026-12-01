"""Checkout entry point and deployment orchestration."""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import native
from actions import available_actions, offer_actions
from deployment import State, UserDeployment, private, xdg
from model import Error, digest, qualify
from planning import extension_offers, make_plan, removals
from sources import Sources


def parser():
    cli = argparse.ArgumentParser(description="Manage a personal Linux environment from Git.")
    cli.add_argument("--verbose", action="store_true")
    commands = cli.add_subparsers(dest="command", required=True)
    for name in ("install", "remove", "update", "check", "diff", "status", "list", "doctor"):
        command = commands.add_parser(name)
        command.add_argument("--verbose", action="store_true", default=argparse.SUPPRESS)
        if name in ("install", "remove"):
            command.add_argument("modules", nargs="+")
        if name in ("install", "remove", "update", "check", "diff"):
            scope = command.add_mutually_exclusive_group()
            scope.add_argument("--user-only", action="store_true")
            scope.add_argument("--system-only", action="store_true")
        if name in ("install", "remove", "update"):
            command.add_argument("--dry-run", action="store_true")
            command.add_argument("-y", "--yes", action="store_true", help="Approve the displayed plan")
        if name in ("install", "update"):
            command.add_argument("--adopt", action="store_true")
            command.add_argument("--with-extension", action="append", default=[], metavar="MODULE")
        if name == "check":
            command.add_argument("--notify", action="store_true")
    source = commands.add_parser("source").add_subparsers(dest="action", required=True)
    source.add_parser("list")
    source.add_parser("fetch").add_argument("name")
    return cli


def reconcile_native(state, family):
    pending = state.data.get("native_pending")
    if not pending:
        return
    if pending["family"] != family:
        raise Error("Pending package operation belongs to another distribution")
    records = state.data["system"]["records"]
    for key, entry in pending["entries"].items():
        actual = native.query(family, key)
        if actual == entry["version"] or (entry["version"] and actual == "partial:" + entry["version"]):
            if entry["record"] is None:
                records.pop(key, None)
            else:
                records[key] = entry["record"]
    del state.data["native_pending"]
    state.save()


def plan_changes(scope, old, desired, family, verify):
    changed = []
    actual = {}
    for key in sorted(old.keys() | desired.keys()):
        previous, candidate = old.get(key), desired.get(key)
        if verify and scope == "system" and (
            (previous and previous.get("version")) or (candidate and candidate.get("package"))
        ):
            actual[key] = native.query(family, key)
            if actual[key] and not (previous and previous.get("version")):
                raise Error(f"Untracked native package {native.package_name(key)} is installed")
        if candidate != previous or (key in actual and candidate and candidate.get("package")
                                     and actual[key] != candidate.get("version")):
            changed.append(key)
    return changed, actual


def show_plan(scope, old, desired, changed, roots, actual, verbose):
    for key in changed:
        before, after = old.get(key), desired.get(key)
        action = "Remove" if after is None else "Install" if before is None else "Update"
        role = "explicit" if key in roots else "dependency"
        print(f"{scope}: {action} {key} ({role})")
        if after and after["deps"]:
            print("  Requires " + ", ".join(after["deps"]))
        if after and after.get("native"):
            print("  Native dependencies: " + ", ".join(after["native"]))
        if verbose:
            old_paths = set((before or {}).get("paths", ()))
            new_paths = set((after or {}).get("paths", ()))
            for path in sorted(old_paths | new_paths):
                marker = "+" if path not in old_paths else "-" if path not in new_paths else " "
                print(f"  {marker} {path}")
            if key in actual:
                print(f"  Package database: {actual[key] or 'absent'}")
    for key in sorted(set(roots) - set(desired)):
        print(f"{scope}: Pending {key}")


def needs_sudo(old, desired, keys, actual):
    return any((desired.get(k) or {}).get("package") or (
        (old.get(k) or {}).get("package") and (k not in actual or actual[k])) for k in keys)


def system_apply(state, family, desired, order, changed, actual, artifacts):
    records = state.data["system"]["records"]
    if artifacts:
        entries = {key: {"record": desired[key], "version": desired[key]["version"]} for key in artifacts}
        state.data["native_pending"] = {"family": family, "entries": entries}
        state.save()
        try:
            native.install(family, artifacts.values())
        finally:
            reconcile_native(state, family)
        if any(records.get(key) != desired[key] for key in artifacts):
            raise Error("Native package database did not confirm all installations")
    # Include packages that were replaced by modules with no system payload.
    retained = {k for k, rec in desired.items() if rec["package"]}
    obsolete = [k for k in removals(records, retained)
                if records[k].get("package") and actual.get(k)]
    if obsolete:
        entries = {key: {"record": desired.get(key), "version": None} for key in obsolete}
        state.data["native_pending"] = {"family": family, "entries": entries}
        state.save()
        try:
            native.remove(family, obsolete)
        finally:
            reconcile_native(state, family)
        if any(records.get(key, {}).get("package") for key in obsolete):
            raise Error("Native package database did not confirm all removals")
    for key in changed:
        if key in desired:
            records[key] = desired[key]
        else:
            records.pop(key, None)
    state.save()


def notify(state, pending, offers):
    fingerprint = digest([pending, offers])
    if not pending and not offers:
        path = state.path / "notification"
        path.unlink(missing_ok=True)
        return
    path = state.path / "notification"
    if path.exists() and path.read_text() == fingerprint:
        return
    executable = shutil.which("notify-send")
    if executable and subprocess.run(
        [executable, "Personal environment", "Updates or extensions are available. Run ./home check."],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
    ).returncode == 0:
        path.write_text(fingerprint)


def operate(args, state, sources, user, cache):
    data = state.data
    command = args.command
    discovery = command in ("check", "diff")
    dry = getattr(args, "dry_run", False)
    scopes = ["user", "system"]
    if args.user_only:
        scopes = ["user"]
    elif args.system_only:
        scopes = ["system"]
    family = native.distro() if "system" in scopes else None
    if not discovery and not dry:
        if "user" in scopes:
            user.recover()
        if "system" in scopes:
            reconcile_native(state, family)
    if command == "remove":
        modules, unavailable = {}, set()
    else:
        modules, unavailable = sources.load(
            candidates=command in ("update", "check", "diff"),
            fetch=command in ("check", "update") and not dry,
        )
    plans = {}
    actions = []
    added_extensions = {qualify(name, modules) for name in getattr(args, "with_extension", [])}
    accepted_extensions = set()
    pending, offers = {}, {}
    for scope in scopes:
        current = data[scope]
        old = current["records"]
        old_roots = set(current["roots"])
        roots = set(old_roots)
        explicit = set()
        if command == "remove":
            for name in args.modules:
                matches = set().union(*(set(data[s]["roots"]) | data[s]["records"].keys() for s in ("user", "system")))
                roots.discard(qualify(name, matches))
        elif command == "install":
            explicit = {qualify(name, modules.keys() | old.keys()) for name in args.modules}
            roots.update(explicit)

        def refresh(key):
            return command in ("update", "check", "diff") or key in explicit or key not in old

        original = make_plan(scope, current, roots, modules, refresh, unavailable, family)
        scope_offers = {} if command == "remove" else extension_offers(modules, original[0], old_roots)
        if added_extensions:
            for key in sorted(added_extensions):
                if key in scope_offers or (key in original[0] and modules[key].extends):
                    roots.add(key)
                    explicit.add(key)
                    accepted_extensions.add(key)
        desired, order, selected = make_plan(scope, current, roots, modules, refresh, unavailable, family)
        for key in desired.keys() - old.keys() - explicit - old_roots:
            if key in modules and modules[key].extends:
                if not discovery:
                    raise Error(f"Extension {key} requires explicit approval; name it in install or use --with-extension")
        for key, targets in scope_offers.items():
            if key not in explicit:
                offers[key] = [targets, modules[key].fingerprint(scope)]
        if command == "install" and scope == "user":
            actions = available_actions(data, modules, explicit, desired)
        changed, actual = plan_changes(scope, old, desired, family, not discovery)
        show_plan(scope, old, desired, changed, roots, actual, args.verbose or command == "diff")
        if roots != old_roots:
            print(f"{scope}: Explicit modules: {', '.join(sorted(roots)) or '(none)'}")
        if command == "remove":
            for key in old_roots - roots:
                if key in desired:
                    print(f"{scope}: Retaining {key} as a dependency")
        plans[scope] = (roots, old, desired, order, selected, changed, actual)
        pending.update({f"{scope}/{k}": desired.get(k, {}).get("fingerprint") for k in changed})
    if added_extensions - accepted_extensions:
        raise Error("Extensions unavailable for selected modules: "
                    + ", ".join(sorted(added_extensions - accepted_extensions)))
    for key, (targets, _) in sorted(offers.items()):
        print(f"Available extension: {key} for {', '.join(targets)} (approve with --with-extension {key})")
    if discovery:
        if not pending and not offers:
            print("No changes found.")
        if getattr(args, "notify", False):
            notify(state, pending, offers)
        return
    for identifier, label, _ in actions:
        print(f"Optional user action: {identifier} — {label}")
    sudo = "system" in plans and needs_sudo(plans["system"][1], plans["system"][2],
                                             plans["system"][5], plans["system"][6])
    print("Privileges: sudo for native package operations." if sudo else "Privileges: current user.")
    if "user" in plans:
        roots, old, desired, order, selected, changed, actual = plans["user"]
        links = {}
        for key, record in desired.items():
            for path in record["paths"]:
                links[path] = {"module": key, "target": str(user.data / "snapshots" / key / record["fingerprint"] / path)}
        user.verify(links, getattr(args, "adopt", False))
        user_changes = links != data["links"] or any(
            not user.owned(user.destination(path), link["target"]) or not Path(link["target"]).exists()
            for path, link in links.items()
        )
        if user_changes and not changed:
            print("user: Reconcile managed links")
    else:
        user_changes = False
    if not pending and not user_changes and all(set(data[s]["roots"]) == p[0] for s, p in plans.items()):
        print("No changes to apply.")
        if not dry:
            offer_actions(state, user.home, actions)
        return
    if dry:
        return
    if not args.yes and (not sys.stdin.isatty() or input("Apply this plan? [y/N] ").strip().lower() not in ("y", "yes")):
        raise Error("Plan not applied. Use --yes to approve it noninteractively.")

    artifacts = {}
    if "system" in plans:
        roots, old, desired, order, selected, changed, actual = plans["system"]
        for key in order:
            record = desired[key]
            if key not in changed or not record["package"]:
                continue
            if key not in selected:
                retained = record.get("version")
                if not retained:
                    raise Error(f"Restore the source for {key} before repairing its system package")
                suffix = native.FORMATS[family][1]
                artifact = cache / "packages" / family / f"{native.package_name(key)}-{retained}{suffix}"
                if not artifact.is_file():
                    raise Error(f"Restore the source for {key} or its cached package")
                native.preflight(family, key, record["paths"], True)
                artifacts[key] = artifact
            else:
                native.preflight(family, key, record["paths"], bool(old.get(key, {}).get("version")),
                                 selected[key].configs)
                installed = actual.get(key)
                counter, release = native.version(data["counter"], installed and installed.removeprefix("partial:"))
                data["counter"] = counter
                state.save()
                desired[key] = record | {"version": release + "-1"}
                artifacts[key] = native.build(cache, selected[key], family, release,
                                               record["native"] + record["package_dependencies"])
    if "user" in plans:
        for key, module in plans["user"][4].items():
            record = plans["user"][2][key]
            if record["paths"]:
                user.snapshot(module, record["fingerprint"])
        for link in links.values():
            if not Path(link["target"]).exists():
                raise Error(f"Missing snapshot file for {link['module']}: {link['target']}")
    for scope, plan in plans.items():
        data[scope]["roots"] = sorted(plan[0])
    state.save()
    if "system" in plans:
        roots, old, desired, order, selected, changed, actual = plans["system"]
        system_apply(state, family, desired, order, changed, actual, artifacts)
    if "user" in plans:
        user.apply(links, getattr(args, "adopt", False))
        data["user"]["records"] = plans["user"][2]
        state.save()
    offer_actions(state, user.home, actions)


def inspect(args, state, sources, user):
    if args.command == "doctor":
        print(f"Python {sys.version.split()[0]}; Git: {shutil.which('git') or 'missing'}")
        try:
            family = native.distro()
            print(f"Platform {family}; {native.TOOLS[family]}: "
                  f"{shutil.which(native.TOOLS[family]) or 'missing'}; sudo: {shutil.which('sudo') or 'missing'}")
        except Error as exc:
            print(exc)
        print(f"State: {state.path}")
    if args.command in ("status", "doctor"):
        for scope in ("user", "system"):
            current = state.data[scope]
            for key in sorted(current["records"].keys() | set(current["roots"])):
                role = "explicit" if key in current["roots"] else "dependency"
                record = current["records"].get(key)
                result = "recorded" if record else "pending"
                if scope == "system" and record and record.get("package"):
                    actual = native.query(native.distro(), key)
                    result = "installed" if actual == record.get("version") else f"drift ({actual or 'missing'})"
                print(f"{scope}: {key} ({role}, {result})")
        for path, link in state.data["links"].items():
            try:
                healthy = user.owned(user.destination(path), link["target"]) and Path(link["target"]).exists()
            except Error:
                healthy = False
            if not healthy:
                print(f"user: Link drift at {path}")
        for key in ("link_pending", "native_pending"):
            if key in state.data:
                print(f"Interrupted {key.split('_')[0]} operation; rerun an applying command to reconcile.")
    elif args.command == "list":
        modules, _ = sources.load()
        for key, module in sorted(modules.items()):
            extension = f" [extends {', '.join(module.extends)}]" if module.extends else ""
            print(f"{key}{extension}  {module.description}")


def main(repo, argv=None):
    args = parser().parse_args(argv)
    try:
        if os.geteuid() == 0:
            raise Error("Run ./home as your normal user. The manager invokes sudo for native operations.")
        os.umask(0o077)
        home = Path.home()
        state = State(xdg(home, "XDG_STATE_HOME", ".local/state") / "personal-home")
        cache = private(xdg(home, "XDG_CACHE_HOME", ".cache") / "personal-home")
        sources = Sources(repo, cache)
        checkouts = [repo, *(sources.location(name) for name, spec in sources.specs.items() if "path" in spec)]
        user = UserDeployment(home, state, xdg(home, "XDG_DATA_HOME", ".local/share") / "personal-home", checkouts)
        with state.locked():
            if args.command == "source":
                if args.action == "list":
                    for name, spec in sorted(sources.specs.items()):
                        locator = "Git URL" if "url" in spec else "local checkout"
                        print(f"{name}: {locator}" + (" (optional)" if spec.get("optional") else ""))
                else:
                    if args.name not in sources.specs:
                        raise Error(f"Unknown source: {args.name}")
                    revision = sources.revision(args.name, True)
                    if revision is None:
                        raise Error(f"Source {args.name} has no commit")
                    print(f"{args.name}: {revision}")
            elif args.command in ("status", "list", "doctor"):
                inspect(args, state, sources, user)
            else:
                operate(args, state, sources, user, cache)
        return 0
    except (Error, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"home: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("home: interrupted", file=sys.stderr)
        return 130
