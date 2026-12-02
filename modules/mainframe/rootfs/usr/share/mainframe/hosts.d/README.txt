Each *.toml file defines one host. The filename stem is its identifier.

Example university.toml (do not put actual passwords in this file):

label = "University mainframe"
address = "mainframe.example.org"
port = 992
tls = true
model = 2
# password_entry = "university/mainframe"

Prefer a private HOME extension with independent files in this directory.

For a VPN-only plaintext host, set tls = false and port = 23 (the default
when TLS is disabled). Password fill is supported with either setting.
The launcher does not verify VPN connectivity.
