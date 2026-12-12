# Shared prompt for interactive Bash on macOS and Linux.
case $- in
  *i*) ;;
  *) return ;;
esac

alias y='yazi'

# Find user-installed Starship and Homebrew without depending on the parent shell.
for bin_dir in /usr/local/bin /opt/homebrew/bin "$HOME/.local/bin"; do
  if [ -d "$bin_dir" ]; then
    case ":$PATH:" in
      *":$bin_dir:"*) ;;
      *) PATH="$bin_dir:$PATH" ;;
    esac
  fi
done
export PATH

# Keep machine-specific Bash settings outside the public repository.
if [ -r "$HOME/.bashrc.local" ]; then
  . "$HOME/.bashrc.local"
fi

# Option on macOS / Alt on Linux: move by words in Emacs and Vi modes.
for terminal_dotfiles_keymap in emacs-standard vi-insert vi-command; do
  bind -m "$terminal_dotfiles_keymap" '"\e[1;3D": backward-word'
  bind -m "$terminal_dotfiles_keymap" '"\e[1;3C": forward-word'
done
unset terminal_dotfiles_keymap

# Match Zsh: ordinary SSH uses compatible terminfo on every destination.
# Leave the local terminal's TERM unchanged.
ssh() {
  TERM=xterm-256color command ssh "$@"
}

if command -v zoxide >/dev/null 2>&1; then
  eval "$(zoxide init bash)"
fi

if command -v starship >/dev/null 2>&1; then
  eval "$(starship init bash)"
  _terminal_dotfiles_refresh_kube_prompt() {
    # Starship renders PS1 inside its precmd, before the final Kitty marks.
    if declare -F _terminal_dotfiles_refresh_kube_state >/dev/null; then
      _terminal_dotfiles_refresh_kube_state starship
      return
    fi
    local kube_prompt helper="$HOME/.config/terminal-dotfiles/kube-environment"
    if [[ -n ${KUBIE_ACTIVE-} && -x $helper ]] &&
       kube_prompt=$("$helper" 2>/dev/null) && [[ -n $kube_prompt ]]; then
      export TERMINAL_DOTFILES_KUBE_PROMPT="$kube_prompt"
    else
      unset TERMINAL_DOTFILES_KUBE_PROMPT
    fi
  }
  # On reload, restore the user callback wrapped by the previous configuration.
  if [[ ${starship_precmd_user_func-} == _terminal_dotfiles_refresh_kube_prompt ]]; then
    starship_precmd_user_func=${_terminal_dotfiles_previous_starship_precmd:-:}
  fi
  # Starship runs the preserved PROMPT_COMMAND after the user callback and
  # before rendering PS1. Include any array entries it left after starship_precmd.
  if declare -F starship_precmd >/dev/null &&
     [[ ${STARSHIP_PROMPT_COMMAND-} != *'_terminal_dotfiles_refresh_kube_prompt'* ]]; then
    if [[ ${PROMPT_COMMAND[0]-} == starship_precmd ]] && (( ${#PROMPT_COMMAND[@]} > 1 )); then
      for terminal_dotfiles_hook in "${PROMPT_COMMAND[@]:1}"; do
        STARSHIP_PROMPT_COMMAND+=$'\n'"$terminal_dotfiles_hook"
      done
      unset terminal_dotfiles_hook
      PROMPT_COMMAND=(starship_precmd)
    fi
    STARSHIP_PROMPT_COMMAND+=$'\n_terminal_dotfiles_refresh_kube_prompt'
  fi
fi

# Publish local prompt state explicitly, including shells nested by Kubie.
if [[ -n ${KITTY_WINDOW_ID-} && -z ${SSH_TTY-}${SSH_CONNECTION-} ]]; then
  _terminal_dotfiles_publish_state() {
    local phase=$1 directory=$PWD context=${_terminal_dotfiles_kube_label-} encoded
    local namespace=${_terminal_dotfiles_kube_namespace-}
    directory=${directory//[[:cntrl:]]/}
    directory=${directory//\\/\\\\}; directory=${directory//\"/\\\"}
    context=${context//\\/\\\\}; context=${context//\"/\\\"}
    context=${context//$'\033'/\\u001b}; context=${context//[[:cntrl:]]/}
    namespace=${namespace//\\/\\\\}; namespace=${namespace//\"/\\\"}
    namespace=${namespace//[[:cntrl:]]/}
    encoded=$(printf '{"v":1,"pid":%s,"phase":"%s","cwd":"%s","context":"%s","command":"","kube_env":"%s","kube_color":"%s","kube_category":"%s","kube_namespace":"%s"}' \
      "$$" "$phase" "$directory" "$context" "${_terminal_dotfiles_kube_env-}" "${_terminal_dotfiles_kube_color-}" "${_terminal_dotfiles_kube_category-}" "$namespace" | command base64 | command tr -d '\r\n')
    printf '\033]1337;SetUserVar=terminal_dotfiles_state=%s\007' "$encoded"
  }
  _terminal_dotfiles_refresh_kube_state() {
    local metadata kube_prompt helper="$HOME/.config/terminal-dotfiles/kube-environment"
    unset TERMINAL_DOTFILES_KUBE_PROMPT
    _terminal_dotfiles_kube_label=''
    _terminal_dotfiles_kube_env=''
    _terminal_dotfiles_kube_color=''
    _terminal_dotfiles_kube_category=''
    _terminal_dotfiles_kube_namespace=''
    # Read two plain tab records and the colored prompt from one resolution.
    if [[ -n ${KUBIE_ACTIVE-} && -x $helper ]] &&
       metadata=$("$helper" --state --with-category --with-prompt 2>/dev/null) && [[ -n $metadata ]]; then
      {
        IFS=$'\t' read -r _terminal_dotfiles_kube_env _terminal_dotfiles_kube_color _terminal_dotfiles_kube_label
        IFS=$'\t' read -r _terminal_dotfiles_kube_category _terminal_dotfiles_kube_namespace
        IFS= read -r kube_prompt
      } <<< "$metadata"
      if [[ -n $kube_prompt && ${1-} == starship ]]; then
        export TERMINAL_DOTFILES_KUBE_PROMPT="$kube_prompt"
      fi
    fi
    _terminal_dotfiles_publish_state prompt
  }
  _terminal_dotfiles_kubie_title() {
    local previous_status=$?
    if [[ ${STARSHIP_PROMPT_COMMAND-} != *'_terminal_dotfiles_refresh_kube_prompt'* ]]; then
      _terminal_dotfiles_refresh_kube_state
    fi
    # Expand the exit status with the prompt, after all PROMPT_COMMAND hooks.
    local mark='\[\e]133;D;$?\a\e]133;A\a\]'
    [[ ${PS1-} == *"$mark"* ]] || PS1="$mark${PS1-}"
    return "$previous_status"
  }
  _terminal_dotfiles_tab_command() {
    # History can contain private data or a different command (HISTIGNORE).
    _terminal_dotfiles_publish_state running
    printf '\033]133;C\007'
  }
  if [[ ${PROMPT_COMMAND[*]-} != *'_terminal_dotfiles_kubie_title'* ]]; then
    if [[ $(declare -p PROMPT_COMMAND 2>/dev/null) == 'declare -a '* ]]; then
      PROMPT_COMMAND+=(_terminal_dotfiles_kubie_title)
    else
      # PROMPT_COMMAND is a scalar in this branch (also on macOS Bash 3.2).
      # shellcheck disable=SC2178,SC2128
      PROMPT_COMMAND="${PROMPT_COMMAND:+${PROMPT_COMMAND[0]}; }_terminal_dotfiles_kubie_title"
    fi
  fi
  if (( BASH_VERSINFO[0] > 4 || BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] >= 4 )) &&
     [[ ${PS0-} != *'_terminal_dotfiles_tab_command'* ]]; then
    PS0+='$( _terminal_dotfiles_tab_command )'
  fi
fi
