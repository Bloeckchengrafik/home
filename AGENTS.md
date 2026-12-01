## Repository purpose

Maintain a lightweight personal Linux environment manager for CachyOS, Arch, Fedora and Ubuntu or Debian. Favor native Linux behavior and simple repository modules. Avoid templating, profiles, custom package repositories, privileged services and native package hooks. Optional module actions run only after separate interactive consent as the current user.

### Where to work

| Path | Responsibility |
| --- | --- |
| `home`, `src/cli.py` | Checkout launcher, commands, plans and application order |
| `src/model.py`, `src/planning.py` | Manifest, payload fingerprints, dependencies, extensions and claims |
| `src/sources.py` | Git declarations, fetches and candidate reads |
| `src/native.py` | Distribution detection, pinned nFPM build, ownership checks and package database |
| `src/actions.py` | Explicit one-time user actions and local decisions |
| `src/deployment.py` | State, lock, user snapshots and link journal |
| `modules/`, `systemd/` | Module payloads and optional user notification units |
| `tests/`, `skills/` | Rootless tests, container smoke script and canonical agent guides |

### Constraints

Keep Python standard library only and compatible with 3.11+. Pass subprocess arguments as lists. Build native packages and deploy user files as the invoking user. Put sudo only around package manager mutations. Keep `check` free of deployment operations and read candidates without modifying checkout files.

Use the [module schema](README.md#write-a-module) and [source semantics](README.md#configure-sources-and-extensions). Use full identifiers for cross-source dependencies. Extensions have independent ownership and require explicit activation. Keep secrets outside payloads and avoid logging Git URLs or artifact contents.

### Validation and skills

Run `python3 -m unittest discover -s tests -v`. Use temporary homes, Git repositories and mocked native subprocesses. For adapter or packaging changes, try the relevant `tests/container-smoke.sh <family>` in an isolated container.

Keep the six `skills/<name>/SKILL.md` files canonical. To expose one to an agent, symlink its entire directory into that harness's configured skills directory. Point the link at this checkout and keep the repository checkout in place so relative references resolve.

Review [architecture decisions](ARCHITECTURE.md) before introducing new abstractions. Prefer adding one manifest field or adapter behavior with a clear need over new layers.
