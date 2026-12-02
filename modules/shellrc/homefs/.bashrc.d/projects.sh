gclone() {
  local output
  local status

  output="$(command "$HOME/dev/bin/gclone-bin" "$@")"
  status=$?

  [[ $status -eq 0 ]] || {
    printf '%s\n' "$output"
    return "$status"
  }

  local target
  target="$(printf '%s\n' "$output" |
    sed -n 's/^__GCLONE_CD__=//p' |
    tail -n1)"

  printf '%s\n' "$output" | grep -v '^__GCLONE_CD__='

  if [[ -n "$target" ]]; then
    cd "$target" || return
  fi
}

unalias p 2>/dev/null
p() {
  local root="${DEV_ROOT:-$HOME/dev}"

  if [[ $# -gt 0 ]]; then
    local target
    target="$(zoxide query "$@")" || return

    cd "$target" || return
    return
  fi

  local selected

  selected="$(
    find "$root" \
      \( -type d -o -type f \) \
      -name .git \
      -printf '%h\n' 2>/dev/null |
      sort -u |
      sed "s|^$root/||" |
      fzf \
        --height=40% \
        --reverse \
        --border \
        --prompt='project> '
  )" || return

  cd "$root/$selected" || return
}
