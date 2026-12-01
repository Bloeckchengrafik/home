## Personal Environment Manager

Keep Linux packages, tools and configuration in a Git repository. The manager runs from the checkout with Python 3.11+ and Git. System deployment also needs sudo and the distribution's package manager.

```bash
git clone <repository> home
cd home
./home install ssh git
```

The included modules declare baseline native packages. `workstation` groups `core`, `ssh` and `git` through dependencies. Add your own scripts and configuration under the modules that own them.

### Commands

| Command | Behavior |
| --- | --- |
| `./home install ssh git` | Select explicit modules from local working trees and previously fetched URL sources. Install dependencies in the same plan. |
| `./home remove workstation` | Drop an explicit selection and prune dependencies no longer required. A module required by another selection stays installed. |
| `./home check` | Fetch and compare committed candidates. Report pending changes and extensions. |
| `./home diff` | Show paths and actions for committed candidates already available locally. File contents stay out of output. |
| `./home update` | Fetch, plan and apply approved changes from committed candidates. |
| `./home list` / `status` / `doctor` | List available modules, show deployment and package state, or diagnose local prerequisites and drift. |
| `./home source list` / `source fetch private` | List sources or fetch a named source. |

Use `--user-only` or `--system-only` to select one scope. Each scope remembers its explicit selections independently. Applying commands support `--dry-run` and `--yes`. Dry runs use local candidates and query the native database without building or installing packages. Use `--verbose` for paths and, when queried, native package versions. The manager asks before applying a plan. The native package manager can also ask to approve its own transaction.

### Write a module

Put `module.toml` in `modules/<name>/`. Module and source names use lower case ASCII letters, digits and hyphens, start with a letter or digit, and are at most 63 characters long. All sections and fields below are optional. Unrecognized fields are errors.

```toml
[module]
description = "Example environment"

[depends]
modules = ["public:core"]

[depends.packages]
common = ["jq"]
arch = ["openssh"]
fedora = ["openssh-clients"]
debian = ["openssh-client"]

[files]
config = ["etc/example.conf"]

[files.mode]
"rootfs/etc/example.conf" = "0640"
```

`[module].description` is a single line. `[depends].modules` is a list of module identifiers. Package lists accept native package names. The manager combines `common` with the selected distribution family. `[files].config` lists paths relative to `rootfs/` and must identify regular files.

`rootfs/` holds files relative to the system root, under `etc/`, `usr/`, `opt/` or `var/`. Use portable system path characters (ASCII letters, digits, dot, underscore, plus, at sign and hyphen). `homefs/` is relative to the actual home directory. For example, `homefs/.local/bin/tool` deploys to `~/.local/bin/tool`. Use the XDG layout you expect on your machines.

Either payload can be empty or absent. Empty directories are ignored. File modes and executable bits are preserved for working tree installs. Git candidates store regular file modes as 0644 or 0755, and Git preserves symlink targets. Use `[files.mode]` with a payload-prefixed path and a quoted octal mode to set permissions explicitly across checkouts. Special permission bits, absolute symlinks, directory symlinks and symlink chains are rejected. A relative symlink must target a regular file in the same payload. Validate a new module with `./home install <name> --dry-run --verbose`.

### Optional install actions

A module can offer a named, one-time setup step after a successful interactive install. For example, the Git module offers to add its managed config include to `~/.gitconfig`. Git writes the include using its normal configuration command and keeps existing settings. Uninstalling the module leaves the include entry in place.

```toml
[actions]
add-include = "Add the managed Git config include to ~/.gitconfig"
```

Put a standalone, executable script with a shebang at `actions/add-include` inside the module. The manager runs a temporary copy from the user's home directory as the current user. Review actions from trusted sources just as you would other scripts. Keep them safe to retry if a run fails or is interrupted.

At `[y/~/n]`, choose `y` to run now, `~` or Enter to defer, or `n` to permanently dismiss that module action in local state. A later `install` can offer deferred actions even when the module is already installed. An action stays eligible after a failure. Dry runs, system-only installs, updates, and noninteractive installs never run actions. `--yes` approves the deployment plan and leaves action consent separate.

### Configure sources and extensions

The tracked `sources.toml` starts with a local `public` source. Use gitignored `sources.local.toml` to add or override declarations by name.

```toml
[sources.private]
url = "git@github.com:example/home-private.git"
ref = "main"
optional = true
```

Each source uses exactly one of `path` or `url`. Relative paths are based on the manager checkout. A URL source defaults to the remote `HEAD` and uses a private bare Git cache. A local Git source uses its configured branch upstream for candidate fetches or its local `HEAD` when no upstream is configured. An explicit `ref` selects a different candidate. Use ordinary Git and SSH configuration for authentication.

```bash
./home install ssh git
./home source fetch private
./home install private:aliases
```

Use `source:module` across repositories. Short names work when unambiguous. Fetch failures for optional sources keep their installed modules and required dependencies. A selected module that disappears from an available revision needs to be removed explicitly or restored.

Declare an extension in its own module with `[extends]` and `modules = ["public:ssh"]`. The targets are also dependencies. The plan offers an extension when all targets are in the selected graph. Approve an extension by naming it in `install` or using `--with-extension private:ssh-extra` in an applying command. An approved extension remains an explicit selection until removed.

Use independent files for extensions. For example, arrange for your existing SSH configuration to include `~/.ssh/config.d/*.conf` and deploy `homefs/.ssh/config.d/private.conf` from the private source.

### Installation and recovery

System modules with files or native package dependencies get packages named `personal-home-<source>.<module>`. Native packages are built locally with checksum pinned nFPM 2.49.0 for x86-64, arm64, ppc64le and s390x. The native package manager handles package ownership and declared configuration files. Confirm the transaction it displays, including any dependency changes.

Arch and CachyOS use `pacman -U` with the existing package databases. If mirrors and local metadata are out of sync, complete your regular full system upgrade separately and retry. Fedora uses DNF, and Ubuntu and Debian use APT. Native conffiles, RPM `%config(noreplace)` and pacman backups keep their respective distribution semantics. [nFPM configuration](https://nfpm.goreleaser.com/docs/configuration/) · [pacman manual](https://man.archlinux.org/man/pacman.8) · [DNF install](https://dnf5.readthedocs.io/en/latest/commands/install.8.html) · [APT manual](https://manpages.debian.org/trixie/apt/apt-get.8.en.html)

User links point at versioned snapshots under `${XDG_DATA_HOME:-~/.local/share}/personal-home/snapshots`. Edit the module in Git and redeploy to change managed contents. `--adopt` moves an unmanaged file or link to a named backup beside it and prints the backup path. Remove the module and rename the backup to restore it. Uninstall leaves unrelated files, changed links and parent directories in place.

State is in `${XDG_STATE_HOME:-~/.local/state}/personal-home`. Git objects, nFPM and native artifacts are under `${XDG_CACHE_HOME:-~/.cache}/personal-home`. Preserve the state directory for ownership tracking. Old snapshots and packages are kept for manual recovery. You may prune items that no deployment references and that are no longer needed for repair.

After an interruption, inspect `./home status` and repeat the applying command or run `./home update`. The manager records selected roots, verifies package versions against the native database, and journals individual link replacements. Package and user changes can succeed independently. Native package removal can leave config backups or retained conffiles according to distro policy.

System payloads and native dependencies are trusted software. Review source revisions before approving their system changes. Put actual secrets in your credential manager or other local storage outside payloads. User snapshots can be modified by the same user, so their contents should be treated as deployed configuration. The state lock coordinates invocations for one user and XDG state directory. Use one managing account per machine for the shared native package namespace.

Update the manager itself with normal Git commands in its checkout. Candidate reads never replace your editable files. If you have local commits that are not upstream, use an explicit local ref without an upstream or explicitly install the relevant working tree module.

### Notifications and tests

Copy `systemd/personal-home-check.{service,timer}` into `~/.config/systemd/user/`. Set the service's `ExecStart` to your checkout path if it differs from `~/home/home`, then enable it with `systemctl --user enable --now personal-home-check.timer`. It runs discovery only. When `notify-send` succeeds, the last pending plan is remembered to avoid repeated alerts.

```bash
python3 -m unittest discover -s tests -v
tests/container-smoke.sh arch
tests/container-smoke.sh fedora
tests/container-smoke.sh debian
```

The ordinary suite uses temporary directories and mock package commands. The optional smoke script needs Docker or `CONTAINER_ENGINE=podman`, network access and a disposable container. It prepares the container's package databases as part of setup.

See [architecture decisions](ARCHITECTURE.md) and [repository instructions](AGENTS.md) for implementation details.
