
zipsh() (
  local archive="$1"
  local mountpoint
  local status

  if [[ -z "$archive" || ! -f "$archive" ]]; then
    echo "Usage: zipsh <archive.zip|archive.jar>" >&2
    return 1
  fi

  archive="$(realpath "$archive")"
  mountpoint="$(mktemp -d)"

  trap 'fusermount3 -u "$mountpoint" 2>/dev/null || fusermount -u "$mountpoint" 2>/dev/null; rmdir "$mountpoint"' EXIT

  if ! archivemount -o uid="$(id -u)",gid="$(id -g)" "$archive" "$mountpoint"; then
    echo "Failed to mount $archive" >&2
    return 1
  fi

  echo "Entering $archive"
  echo "Changes will be saved when you exit."

  (
    cd "$mountpoint" || exit 1
    "${SHELL:-/bin/bash}" -i
  )
  status=$?

  return "$status"
)
