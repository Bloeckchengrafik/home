_personal_home_setup_ssh() {
    [[ $- == *i* ]] && command -v keychain >/dev/null 2>&1 || return 0
    local agent_env identities key="$HOME/.ssh/id_rsa" fingerprint

    if ! { [[ -S ${SSH_AUTH_SOCK:-} ]] &&
           { identities=$(command ssh-add -l -E sha256 2>/dev/null) || [[ $? == 1 ]]; }; }; then
        agent_env=$(command keychain --quiet --eval --noask) || return 0
        eval "$agent_env"
        identities=$(command ssh-add -l -E sha256 2>/dev/null) || [[ $? == 1 ]] || return 0
    elif [[ -n ${SSH_CONNECTION:-}${SSH_CLIENT:-}${SSH_TTY:-} ]]; then
        # An inherited agent in an SSH session may be forwarded from another machine.
        return 0
    fi

    [[ -t 0 && -f $key && -r $key ]] || return 0
    fingerprint=$(command ssh-keygen -E sha256 -lf "$key.pub" 2>/dev/null | awk '{print $2; exit}')
    if [[ -n $fingerprint ]] &&
       awk -v fingerprint="$fingerprint" '$2 == fingerprint { found = 1 } END { exit !found }' <<< "$identities"; then
        return 0
    fi

    # Keep the prompt on this terminal even when the desktop sets SSH_ASKPASS.
    SSH_ASKPASS_REQUIRE=never command ssh-add "$key" </dev/tty || true
}
_personal_home_setup_ssh
unset -f _personal_home_setup_ssh
