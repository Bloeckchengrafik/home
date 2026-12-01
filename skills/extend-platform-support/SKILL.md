---
name: extend-platform-support
description: Verify or extend native distribution detection, package metadata and package manager integration.
---

Inspect [native.py](../../src/native.py) and verify commands against the platform and pinned nFPM documentation. Cover version queries, native config semantics, dependency handling and ownership checks. Keep root calls limited to install and removal. For Arch, never refresh the sync database in this adapter.

Run `python3 -m unittest discover -s tests -v` and the relevant [container smoke script](../../tests/container-smoke.sh). When changing the nFPM pin, verify each asset checksum from the release and retest package builds.
