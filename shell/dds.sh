# shellcheck shell=bash
# Managed by dds-switch. Source this file from ~/.bashrc.

_DDS_SWITCH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_DDS_SWITCH_PY="${_DDS_SWITCH_ROOT}/bin/dds_switch.py"
_DDS_SWITCH_ENV="${DDS_SWITCH_CONFIG_DIR:-$HOME/.config/dds-switch}/current.env"

# Load persisted global DDS settings into every new interactive terminal.
if [ -r "$_DDS_SWITCH_ENV" ]; then
    # shellcheck disable=SC1090
    source "$_DDS_SWITCH_ENV"
fi

# Ensure ~/.local/bin is in PATH for the non-interactive dds-switch shim.
case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) export PATH="$HOME/.local/bin:$PATH" ;;
esac

dds() {
    local emit_file rc
    emit_file="$(mktemp "${TMPDIR:-/tmp}/dds-switch.XXXXXXXX")" || {
        python3 "$_DDS_SWITCH_PY" "$@"
        return $?
    }
    python3 "$_DDS_SWITCH_PY" --emit-shell "$emit_file" "$@"
    rc=$?
    if [ "$rc" -eq 0 ] && [ -s "$emit_file" ]; then
        # shellcheck disable=SC1090
        source "$emit_file"
    fi
    rm -f -- "$emit_file"
    return "$rc"
}

_dds_complete() {
    local cur
    COMPREPLY=()
    cur="${COMP_WORDS[COMP_CWORD]}"

    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=( $(compgen -W "use temp status check host init clean menu" -- "$cur") )
        return 0
    fi
    case "${COMP_WORDS[1]}" in
        use|temp)
            if [ "$COMP_CWORD" -eq 2 ]; then
                COMPREPLY=( $(compgen -W "zenoh fastdds cyclonedds" -- "$cur") )
            elif [[ "$cur" == -* ]]; then
                COMPREPLY=( $(compgen -W "--host --domain --localhost --discovery-range --cyclonedds-uri --session --no-daemon-stop --no-service --skip-install-prompt --check" -- "$cur") )
            fi
            ;;
        host)
            if [ "$COMP_CWORD" -eq 2 ]; then
                COMPREPLY=( $(compgen -W "list add rm use" -- "$cur") )
            fi
            ;;
        check)
            COMPREPLY=( $(compgen -W "--doctor" -- "$cur") )
            ;;
        init)
            COMPREPLY=( $(compgen -W "--role --host-ip --listen-port --overwrite-zenoh --no-bashrc --install-service" -- "$cur") )
            ;;
        clean)
            COMPREPLY=( $(compgen -W "--all --keep --include-legacy --yes" -- "$cur") )
            ;;
    esac
    return 0
}

if [ -n "${BASH_VERSION:-}" ]; then
    complete -F _dds_complete dds
fi
