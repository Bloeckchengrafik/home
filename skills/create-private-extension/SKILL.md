---
name: create-private-extension
description: Extend a public module with additive configuration in a private Git source.
---

Add the private source to `sources.local.toml` and fetch it with `./home source fetch <source>`. In the private repository, add a module with `[extends].modules` pointing at the full public identifier. Use new paths such as SSH or Git include snippets. Keep credentials outside the payload.

Use `./home check` to see the offer and `./home install <public-module> --with-extension <source>:<extension> --dry-run` to review both. See [sources.py](../../src/sources.py) and [planning.py](../../src/planning.py) for candidate selection and approval rules.
