---
name: package-personal-tool
description: Package an existing personal script or utility as a system package or user deployment.
---

Use `homefs/.local/bin/` for a user tool and `rootfs/usr/bin/` when it needs a system installation. Preserve the executable bit and declare required native packages in the manifest. Avoid install-time hooks and keep machine credentials external.

Inspect [native.py](../../src/native.py) for package metadata and [deployment.py](../../src/deployment.py) for snapshot behavior. Run `./home install <name> --dry-run --verbose` and the matching container smoke test for native adapter changes.
