#!/bin/sh
# Run the shipped code with a compatible PsychoPy Studio interpreter.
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
python="$appdata/psychopy4/.python/$version/bin/python"
cd -- "$payload"

check_python() {
  case "$1" in
    /*) ;;
    *) printf '%s\n' '请选择 Python 解释器的绝对路径。' >&2; return 1 ;;
  esac
  if [ ! -f "$1" ] || [ ! -x "$1" ]; then
    printf '未找到可运行的 Python：%s\n' "$1" >&2
    return 1
  fi
  "$1" -E -s -X utf8 launch_studio.py --check-environment
}

message() {
  printf '%s\n' "$1" >&2
  if [ "$os" = Darwin ]; then
    osascript - "$1" <<'APPLESCRIPT'
on run argv
    display alert "Stroop 实验 · Studio 轻量版" message (item 1 of argv)
end run
APPLESCRIPT
  elif [ -n "$display" ] && command -v zenity >/dev/null 2>&1; then
    zenity --error --text="$1"
  elif [ -n "$display" ] && command -v kdialog >/dev/null 2>&1; then
    kdialog --error "$1"
  elif [ -n "${DISPLAY:-}" ] && command -v xmessage >/dev/null 2>&1; then
    xmessage -center "$1"
  elif command -v notify-send >/dev/null 2>&1; then
    notify-send 'Stroop 实验 · Studio 轻量版' "$1"
  fi
}

pick_python() {
  prompt="请选择 PsychoPy Studio $version 环境中的 bin/python。也可启动 Studio 初始化环境，或使用完整 Bundle。"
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
    message "$prompt 图形文件选择需要 Zenity 或 KDialog。也可在终端以 --python /完整路径/bin/python 启动。" || :
    return 2
  fi
}

case "$#" in
  0) ;;
  1) [ "$1" = --check-environment ] || exit 2; check_python "$python"; exit ;;
  2) case "$1" in
       --check-environment) check_python "$2"; exit ;;
       --python) python=$2 ;;
       *) exit 2 ;;
     esac ;;
  *) exit 2 ;;
esac

while ! problem=$(check_python "$python" 2>&1); do
  printf '%s\n' "$problem" >&2
  if python=$(pick_python); then
    [ -n "$python" ] || exit 0
  else
    status=$?
    if [ "$os" = Linux ] && [ "$status" -eq 1 ]; then exit 0; fi
    exit "$status"
  fi
done
if ! problem=$("$python" -E -s -X utf8 launch_studio.py 2>&1); then
  message "$problem" || :
  exit 1
fi
