for _personal_home_bashrc_fragment in "$HOME"/.bashrc.d/*.sh; do
    if [[ -f "$_personal_home_bashrc_fragment" && -r "$_personal_home_bashrc_fragment" ]]; then
        source "$_personal_home_bashrc_fragment"
    fi
done
unset _personal_home_bashrc_fragment
