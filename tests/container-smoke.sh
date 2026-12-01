#!/usr/bin/env bash
# Run in a disposable container. Requires access to distro mirrors and GitHub.
set -euo pipefail

case "${1:-}" in
    arch) image=docker.io/library/archlinux:latest ;;
    fedora) image=registry.fedoraproject.org/fedora:latest ;;
    debian) image=docker.io/library/ubuntu:24.04 ;;
    *) echo "Usage: $0 arch|fedora|debian" >&2; exit 2 ;;
esac
repo=$(cd -- "$(dirname -- "$0")/.." && pwd)
"${CONTAINER_ENGINE:-docker}" run --rm -i --security-opt label=disable -v "$repo:/input:ro" "$image" bash -s -- "$1" <<'CONTAINER'
set -euo pipefail
case "$1" in
    arch) pacman -Syu --noconfirm python git sudo jq ;;
    fedora) dnf -y install python3 git sudo jq shadow-utils ;;
    debian)
        apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get -y install python3 git sudo jq ca-certificates
        ;;
esac
useradd -m tester
echo 'tester ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/tester
chmod 440 /etc/sudoers.d/tester
mkdir /tmp/repo
cp -a /input/home /input/src /input/modules /input/sources.toml /tmp/repo/
chown -R tester:tester /tmp/repo
runuser -u tester -- bash <<'USER'
set -euo pipefail
cd /tmp/repo
mkdir -p modules/smoke/{rootfs/usr/bin,rootfs/etc,homefs/.local/bin}
cat > modules/smoke/module.toml <<'MANIFEST'
[depends]
modules = ["git"]
[files]
config = ["etc/personal-home-smoke.conf"]
MANIFEST
printf '#!/bin/sh\necho smoke\n' > modules/smoke/rootfs/usr/bin/personal-home-smoke
chmod 755 modules/smoke/rootfs/usr/bin/personal-home-smoke
ln -s personal-home-smoke modules/smoke/rootfs/usr/bin/personal-home-smoke-link
printf 'release=1\n' > modules/smoke/rootfs/etc/personal-home-smoke.conf
printf '#!/bin/sh\necho user\n' > modules/smoke/homefs/.local/bin/home-smoke
chmod 755 modules/smoke/homefs/.local/bin/home-smoke
git init -q
git add .
git -c user.name=Tester -c user.email=test@example.test commit -qm initial
yes | ./home install smoke --yes || test "${PIPESTATUS[*]}" = "141 0"
test "$(personal-home-smoke-link)" = smoke
test "$(readlink /usr/bin/personal-home-smoke-link)" = personal-home-smoke
test "$(~/.local/bin/home-smoke)" = user
test "$(stat -c %a /usr/bin/personal-home-smoke)" = 755
./home check | grep 'No changes found.'
./home status | grep 'public:smoke (explicit, installed)'
yes | ./home remove smoke --yes || test "${PIPESTATUS[*]}" = "141 0"
test ! -e /usr/bin/personal-home-smoke
test ! -L ~/.local/bin/home-smoke
USER
CONTAINER
