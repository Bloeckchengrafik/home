---
name: debug-deployment
description: Diagnose personal environment package, link, source, or update failures.
---

Start with `./home doctor`, `./home status` and the verbose plan. Use `./home check` to inspect fetched candidates and `./home source fetch <source>` to isolate fetch errors. Preserve the installation state and cached artifacts while diagnosing drift.

Inspect [cli.py](../../src/cli.py) for package reconciliation, [deployment.py](../../src/deployment.py) for interrupted link operations, and [native.py](../../src/native.py) for distro commands. Follow the [recovery notes](../../README.md#installation-and-recovery) before a manual repair.
