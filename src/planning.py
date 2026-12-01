"""Resolve a desired graph against the last recorded deployments."""
from model import Error, claims, ordered, qualify
from native import package_name


def resolve_edges(module, identifiers):
    return sorted({qualify(dep, identifiers) for dep in (*module.dependencies, *module.extends)})


def extension_offers(modules, active, approved=()):
    offers = {}
    for key, module in sorted(modules.items()):
        if not module.extends or key in active or key in approved:
            continue
        try:
            targets = [qualify(name, modules.keys() | set(active)) for name in module.extends]
        except Error:
            continue
        if set(targets) <= set(active):
            offers[key] = targets
    return offers


def make_plan(scope, current, roots, modules, refresh, unavailable, family):
    old = current["records"]
    edges, selected = {}, {}
    identifiers = modules.keys() | old.keys()

    def dependencies(key):
        module = modules.get(key)
        if key in old and (not refresh(key) or key.split(":")[0] in unavailable):
            edges[key] = old[key]["deps"]
        elif module is None:
            raise Error(f"Module {key} has no candidate. Remove it explicitly or restore its source.")
        else:
            edges[key] = resolve_edges(module, identifiers)
            selected[key] = module
        return edges[key]

    # An unavailable source is not grounds for pruning its previously deployed dependencies.
    retained = {k for k in old if k.split(":")[0] in unavailable}
    order = ordered(set(roots) | retained, dependencies)
    desired = {}
    for key in order:
        if key not in selected:
            desired[key] = old[key]
            continue
        module = selected[key]
        files = module.root if scope == "system" else module.home
        native = []
        needs_package = False
        package_dependencies = []
        if scope == "system":
            native = sorted(set(module.packages.get("common", ())) | set(module.packages.get(family, ())))
            needs_package = bool(native or files)
            for dep in edges[key]:
                dependency = desired[dep]
                if dependency.get("package"):
                    package_dependencies.append(package_name(dep))
                else:
                    package_dependencies.extend(dependency.get("package_dependencies", ()))
            package_dependencies = sorted(set(package_dependencies))
        deps = sorted(set(native) | set(package_dependencies))
        desired[key] = {
            "fingerprint": module.fingerprint(scope, family, edges[key], deps),
            "deps": edges[key], "paths": sorted(files), "package": needs_package,
            "package_dependencies": package_dependencies, "native": native,
        }
        if old.get(key, {}).get("fingerprint") == desired[key]["fingerprint"]:
            desired[key] = old[key]
    claims({key: record["paths"] for key, record in desired.items()})
    return desired, order, selected


def removals(old, desired):
    order = ordered(old, lambda key: [dep for dep in old[key]["deps"] if dep in old])
    return [key for key in reversed(order) if key not in desired]
