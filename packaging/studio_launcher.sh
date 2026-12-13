#!/bin/sh
# Run the shipped code with a compatible, validated local PsychoPy interpreter.
set -eu

base=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
os=$(uname -s)
case "$os" in
  Darwin)
    payload="$base/../Resources"
    appdata="$HOME/Library/Application Support"
    ;;
  Linux)
    payload="$base/payload"
    appdata="${XDG_CONFIG_HOME:-$HOME/.config}"
    ;;
  *) exit 2 ;;
esac

if [ "$#" -eq 1 ] && [ "$1" = --build-info ]; then
  exec cat "$payload/build-info.json"
fi

version=$(cat "$payload/studio-version.txt")
display="${DISPLAY:-}${WAYLAND_DISPLAY:-}"
appdata="${STROOP_STUDIO_APPDATA_DIR:-$appdata}"
cache="$appdata/EVC-Lab/stroop-efficacy-learning/local-psychopy.txt"
hint="需要 64 位 Python 3.11、PsychoPy ${version}、PyQt6 和 PTB 键盘。请选择可信环境中的 bin/python，或改用完整独立版（Standalone Bundle）。"
cd -- "$payload"

# macOS does not ship GNU timeout. Keep the deadline outside the candidate
# interpreter so a hang during Python or native module startup is bounded too.
run_probe() (
  "$1" -B -E -s -X utf8 launch_studio.py --check-environment &
  child=$!
  (
    sleep 60 &
    sleeper=$!
    trap 'kill "$sleeper" 2>/dev/null || :; exit 0' TERM
    wait "$sleeper" || exit 0
    kill -KILL "$child" 2>/dev/null || :
  ) </dev/null >/dev/null 2>&1 &
  timer=$!
  status=0
  wait "$child" 2>/dev/null || status=$?
  kill "$timer" 2>/dev/null || :
  wait "$timer" 2>/dev/null || :
  if [ "$status" -eq 137 ]; then printf '%s\n' "PsychoPy 环境检查超时。" >&2; fi
  exit "$status"
)

# Use an owner-only regular file, not a pipe waiting for EOF. An environment's
# startup hook can leave a helper with the probed interpreter's output handles.
capture_python() (
  umask 077
  log=$(mktemp "${TMPDIR:-/tmp}/stroop-local-psychopy.XXXXXX") || exit 1
  trap 'rm -f -- "$log"' 0
  status=0
  if [ "$1" = probe ]; then
    run_probe "$2" >"$log" 2>&1 || status=$?
  else
    "$2" -B -E -s -X utf8 launch_studio.py >"$log" 2>&1 || status=$?
  fi
  if [ "$1" = probe ] || [ "$status" -ne 0 ]; then
    tail -c 65536 "$log"
  fi
  exit "$status"
)

check_python() {
  case "$1" in
    /*/python|/*/python3|/*/python3.[0-9]|/*/python3.[0-9][0-9]) ;;
    *) problem="请选择本机 Python 解释器的完整路径：$1"; return 1 ;;
  esac
  if [ ! -f "$1" ] || [ ! -x "$1" ]; then
    problem="未找到可运行的 Python：$1"
    return 1
  fi
  if ! output=$(capture_python probe "$1" 2>&1); then
    problem="${output:-环境检查失败或超时。}"
    return 1
  fi
  report=$(printf '%s\n' "$output" | sed -n 's/^STROOP_ENV=//p' | tail -n 1)
  if [ -z "$report" ]; then
    problem="未收到运行环境自检结果。"
    return 1
  fi
  return 0
}

discover() {
  saved=''
  case "$appdata" in
    /*) ;;
    *) problem="环境目录必须为绝对路径。"; return 1 ;;
  esac
  if [ -f "$cache" ] && [ -r "$cache" ] && [ ! -L "$cache" ]; then
    IFS= read -r saved < "$cache" || :
  fi
  reasons=''
  for name in saved "$version" current; do
    if [ "$name" = saved ]; then
      [ -n "$saved" ] || continue
      candidate=$saved
    else
      venv="$appdata/psychopy4/.python/$name"
      [ -f "$venv/pyvenv.cfg" ] || continue
      candidate="$venv/bin/python"
      if [ ! -x "$candidate" ] && [ -x "$venv/bin/python3" ]; then
        candidate="$venv/bin/python3"
      fi
      [ "$candidate" != "$saved" ] || continue
    fi
    if check_python "$candidate"; then
      python=$candidate
      return 0
    fi
    reasons="$reasons$candidate
$problem
"
  done
  problem="${reasons:-未找到已验证的本地环境或已初始化的 Studio 环境。}"
  return 1
}

remember() (
  case "$appdata" in /*) ;; *) return 1 ;; esac
  umask 077
  directory=$(dirname -- "$cache")
  mkdir -p -- "$directory" || return 1
  temp=$(mktemp "$directory/.local-psychopy.XXXXXX") || return 1
  if ! printf '%s\n' "$python" > "$temp" || ! mv -f -- "$temp" "$cache"; then
    rm -f -- "$temp"
    return 1
  fi
)

message() {
  printf '%s\n' "$1" >&2
  if [ "$os" = Darwin ]; then
    osascript - "$1" <<'APPLESCRIPT'
on run argv
    display alert "Stroop 实验 · Local PsychoPy 轻量版" message (item 1 of argv)
end run
APPLESCRIPT
  elif [ -n "$display" ] && command -v zenity >/dev/null 2>&1; then
    zenity --error --no-markup --text="$1"
  elif [ -n "$display" ] && command -v kdialog >/dev/null 2>&1; then
    kdialog --error "$1"
  elif [ -n "${DISPLAY:-}" ] && command -v xmessage >/dev/null 2>&1; then
    xmessage -center "$1"
  elif command -v notify-send >/dev/null 2>&1; then
    notify-send 'Stroop 实验 · Local PsychoPy 轻量版' "$1"
  fi
}

pick_python() {
  prompt="请选择本机 PsychoPy 环境中的 bin/python。"
  if [ "$os" = Darwin ]; then
    osascript - "$prompt" <<'APPLESCRIPT'
on run argv
    try
        return POSIX path of (choose file with prompt (item 1 of argv))
    on error number -128
        return ""
    end try
end run
APPLESCRIPT
  elif [ -n "$display" ] && command -v zenity >/dev/null 2>&1; then
    zenity --file-selection --title="$prompt"
  elif [ -n "$display" ] && command -v kdialog >/dev/null 2>&1; then
    kdialog --getopenfilename "$appdata" --title "$prompt"
  elif [ -t 0 ]; then
    printf '%s\n' "$prompt" >&2
    IFS= read -r selection && printf '%s\n' "$selection"
  else
    message "手动选择需要 Zenity 或 KDialog。也可在终端以 --python /完整路径/bin/python 启动。" || :
    return 2
  fi
}

python=''
problem=''
case "$#" in
  0) discover || : ;;
  1) case "$1" in
       --check-environment) discover || : ;;
       --choose-python) ;;
       *) exit 2 ;;
     esac ;;
  2) case "$1" in
       --check-environment|--python)
         if ! check_python "$2"; then
           printf '%s\n%s\n%s\n' "$2" "$problem" "$hint" >&2
           exit 1
         fi
         python=$2 ;;
       *) exit 2 ;;
     esac ;;
  *) exit 2 ;;
esac

if [ "${1:-}" = --check-environment ]; then
  if [ -z "$python" ]; then
    printf '%s\n%s\n' "$problem" "$hint" >&2
    exit 1
  fi
  printf '%s\n' "$report"
  exit 0
fi

while [ -z "$python" ]; do
  if [ -n "$problem" ]; then
    message "$problem
$hint" || :
  fi
  if selected=$(pick_python); then
    [ -n "$selected" ] || exit 0
    if check_python "$selected"; then python=$selected; fi
  else
    status=$?
    if [ "$os" = Linux ] && [ "$status" -eq 1 ]; then exit 0; fi
    exit "$status"
  fi
done
remember 2>/dev/null || :
if ! problem=$(capture_python launch "$python" 2>&1); then
  message "$problem" || :
  exit 1
fi
