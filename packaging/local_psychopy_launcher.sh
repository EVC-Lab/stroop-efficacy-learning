#!/bin/bash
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

version=$(cat "$payload/psychopy-version.txt")
display="${DISPLAY:-}${WAYLAND_DISPLAY:-}"
appdata="${STROOP_LOCAL_PSYCHOPY_APPDATA_DIR:-$appdata}"
cache="$appdata/EVC-Lab/stroop-efficacy-learning/local-psychopy.txt"
hint="需要 64 位 Python 3.11、PsychoPy ${version}、PyQt6 和 PTB 键盘。请选择可信环境中的 bin/python，或改用完整独立版（Standalone Bundle）。"
cd -- "$payload"

# Bash job control gives each asynchronous job a group on both macOS and Linux,
# even without a terminal. Stop the group even if its original leader exited.
kill_group() {
  kill -KILL -- "-$1" 2>/dev/null || :
}

wait_group() {
  local pid=$1 seconds=$2 status=0
  (sleep "$seconds"; kill_group "$pid") </dev/null >/dev/null 2>&1 &
  watchdog=$!
  wait "$pid" 2>/dev/null || status=$?
  kill_group "$pid"
  kill_group "$watchdog"
  wait "$watchdog" 2>/dev/null || :
  watchdog=''
  return "$status"
}

# A compatible Python is already required. Use only its standard library,
# without site startup hooks or another installed JSON tool.
validate_report() {
  exec "$1" -I -S -B -X utf8 -c '
import json
import sys

with open(sys.argv[1], "rb") as stream:
    data = stream.read(65537)
if len(data) > 65536:
    sys.exit(1)
report = json.loads(data.decode("utf-8"))
executable = report.get("executable") if isinstance(report, dict) else None
if not isinstance(executable, str) or not executable.strip():
    sys.exit(1)
sys.stdout.buffer.write(data)
' "$2"
}

capture_python() (
  set -m
  umask 077
  scratch=$(mktemp -d "${TMPDIR:-/tmp}/stroop-local-psychopy.XXXXXX") || exit 1
  child='' reader='' watchdog='' mode=$1
  cleanup() {
    if [ -n "$watchdog" ]; then kill_group "$watchdog"; fi
    if [ -n "$child" ]; then
      if [ "$mode" = probe ]; then kill_group "$child"
      else kill -KILL "$child" 2>/dev/null || :
      fi
    fi
    if [ -n "$reader" ]; then kill_group "$reader"; fi
    rm -f -- "$scratch/output" "$scratch/tail" "$scratch/report.json" "$scratch/checked.json"
    rmdir -- "$scratch"
  }
  trap cleanup EXIT
  trap 'exit 1' HUP INT TERM
  mkfifo "$scratch/output" || exit 1

  # Keep a bounded diagnostic tail rather than writing all output to disk.
  tail -c 65536 <"$scratch/output" >"$scratch/tail" &
  reader=$!
  status=0
  if [ "$mode" = probe ]; then
    deadline=$((SECONDS + 60))
    "$2" -B -E -s -X utf8 launch_local_psychopy.py --check-environment "$scratch/report.json" \
      </dev/null >"$scratch/output" 2>&1 &
    child=$!
    wait_group "$child" 60 || status=$?
  else
    # In non-monitor mode, wait returns on termination and not on SIGSTOP.
    set +m
    "$2" -B -E -s -X utf8 launch_local_psychopy.py </dev/null >"$scratch/output" 2>&1 &
    child=$!
    # A normal GUI launch is not a probe. Do not stop helpers it opens.
    wait "$child" 2>/dev/null || status=$?
    child=''
    set -m
  fi
  child=''

  # A detached helper can still hold the pipe. Even then the reader must exit.
  wait_group "$reader" 2 || :
  reader=''
  if [ "$mode" = probe ] && [ "$status" -eq 0 ]; then
    result="$scratch/report.json"
    remaining=$((deadline - SECONDS))
    validated=0
    if [ "$remaining" -gt 0 ] && [ -f "$result" ] && [ ! -L "$result" ]; then
      validate_report "$2" "$result" </dev/null >"$scratch/checked.json" 2>/dev/null &
      child=$!
      wait_group "$child" "$remaining" || validated=$?
      child=''
      if [ "$validated" -eq 0 ] && [ -s "$scratch/checked.json" ] && cat "$scratch/checked.json"; then
        exit 0
      fi
    fi
    if [ "$remaining" -le 0 ] || [ "$validated" -eq 137 ]; then
      printf '%s\n' 'PsychoPy 环境检查超时。' >&2
      exit 1
    fi
    printf '%s\n' '未收到运行环境自检结果。' >&2
    exit 1
  fi
  if [ "$status" -ne 0 ]; then
    if [ -s "$scratch/tail" ]; then cat "$scratch/tail"; fi
    if [ "$mode" = probe ] && [ "$status" -eq 137 ]; then
      printf '%s\n' 'PsychoPy 环境检查超时。' >&2
    else
      printf '\nPsychoPy 运行失败，退出代码 %s。\n' "$status" >&2
    fi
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
  if ! report=$(capture_python probe "$1" 2>&1); then
    problem="${report:-环境检查失败或超时。}"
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
