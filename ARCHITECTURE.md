## Architecture decisions

### Checkout as the entry point

A small executable loads standard library Python modules from `src/`. Git distributes manager code and payloads. Updating the checkout itself is a normal Git operation. A local working tree is an explicit install input. Check and update load candidates by commit ID with Git plumbing, and fetch into dedicated refs.

### One graph with two deployment scopes

A dependency-only module expresses a bundle. Extension targets are ordinary required graph edges. First extension activation requires an explicit selection. Resolution produces deterministic dependency order and path claims before applying changes. A record stores resolved edges so removal works without its original source. During an optional source outage, retained records pin their graph.

### Native packages own system files

System artifacts are built as the current user. The manager validates destinations and checks package ownership before handing packages to a native manager via sudo. It delegates config preservation and package dependencies to each platform. Payloads have no maintainer hooks. Packages with native dependencies only are native metapackages.

Versions use `1.0.<counter>-1` with a floor from the clock, persisted counter and installed version. Fingerprints hash effective manifests, paths, bytes, modes and symlink targets separately per scope. The native fingerprint includes the effective dependencies and platform. Unchanged versions are reused where possible.

### User links and recovery

Individual links point to versioned snapshots. Ownership is the recorded destination and exact link target. Adoption preserves the original inode beside the destination. Each link change is journaled before mutation, and native transactions are reconciled against database versions. The lock protects concurrent manager operations under the same XDG state directory.

Recovery covers ordinary process interruption and partial package results. It does not provide power loss durability, isolation from other filesystem writers, automatic recovery of deleted caches, or a cross-scope transaction. A package database reports installed package state. It cannot prove that every installed system file is intact.
