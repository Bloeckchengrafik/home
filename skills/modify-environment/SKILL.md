---
name: modify-environment
description: Change module dependencies, files, and explicit selections without disturbing unrelated deployment paths.
---

Inspect `./home status` and the module manifests. Keep bundles as dependency-only modules. Update paths in the owning module and preserve user files through the existing adoption feature. Review `./home install <name> --dry-run --verbose` for a working tree or `./home diff` for committed candidates.

Check dependency and path behavior in [planning.py](../../src/planning.py) and [model.py](../../src/model.py). Remove dependent explicit selections first when they still require a module you want removed.
