---
name: create-module
description: Create and validate a module in the personal environment repository.
---

Read the [manifest schema](../../README.md#write-a-module) and the existing modules. Create `modules/<name>/module.toml` and add only the payload trees the module needs. Use a dependency-only module for a bundle.

Use namespaced cross-source edges. Declare system conffiles with `[files].config`. Check relative symlinks and ownership against [model.py](../../src/model.py). Run `./home install <name> --dry-run --verbose`. Use the correct scope if validating a scope-specific change.
