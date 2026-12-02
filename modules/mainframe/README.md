# Mainframe

Install with `./home install mainframe`. On Arch/CachyOS install a trusted
c3270 provider separately: the official repository dependency was not verified,
and HOME does not build AUR packages. Fedora and Debian use native dependencies.

Run `mainframe` or open Mainframe from the desktop launcher. Noctalia's dmenu
is preferred when available on Wayland; fzf is the fallback. Use
`mainframe --fzf` to force fzf, `mainframe --list` to list hosts, or
`mainframe university` to bypass selection.

Place one TOML file per host in `/usr/share/mainframe/hosts.d/`. See the
installed README.txt for the schema. Private extensions should declare:

    [extends]
    modules = ["public:mainframe"]

and contribute e.g. `rootfs/usr/share/mainframe/hosts.d/university.toml`.
Never include actual credentials.

The launcher uses a temporary tmux server and a borderless popup that centers
within the terminal or current tmux pane. The popup recenters when you resize.
It reattaches to the same c3270 process, so the connection stays open. If the
terminal becomes narrower than the 3270 model, the display is clipped until
you widen the terminal again. Use `--plain` to bypass the popup.

For optional password fill, set password_entry on a configured host and store its
password in pass. On the correct password field press Ctrl+A then p. This
uses c3270 child-script pipes, checks host and, when required, TLS state, does not submit
the field, and does not use a clipboard or put the password in arguments.
The helper intentionally fails closed if the emulator cannot report the
expected connection metadata. Only printable ASCII passwords are supported.
TLS defaults to true. Explicitly set tls = false for hosts reachable through a
trusted VPN; the default port then becomes 23 and password fill remains available.
The launcher does not verify VPN connectivity.
Do not enable emulator tracing when using this feature. Host-specific
automatic login macros are intentionally left for private extensions.

Requires tmux with borderless popup support. The desktop entry uses the
desktop's configured terminal (Terminal=true).
