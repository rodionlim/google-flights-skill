#!/usr/bin/env bash
set -euo pipefail

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
skill_dir="$(CDPATH= cd -- "$script_dir/.." && pwd)"
cache_root="${XDG_CACHE_HOME:-${HOME:?HOME must be set}/.cache}"
venv_dir="${GOOGLE_FLIGHTS_VENV:-$cache_root/google-flights-search/venv}"
python_command="${GOOGLE_FLIGHTS_PYTHON:-python3}"
venv_python="$venv_dir/bin/python"

if [[ ! -x "$venv_python" ]]; then
  mkdir -p "$(dirname -- "$venv_dir")"
  if command -v uv >/dev/null 2>&1; then
    uv venv --allow-existing --python "$python_command" "$venv_dir"
  else
    if ! command -v "$python_command" >/dev/null 2>&1; then
      echo "bootstrap-error: neither uv nor $python_command is available" >&2
      exit 20
    fi
    if ! "$python_command" -m venv "$venv_dir"; then
      echo "bootstrap-error: could not create a virtual environment; install uv or the Python venv package" >&2
      exit 21
    fi
  fi
fi

if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$venv_python" --requirement "$skill_dir/requirements.txt"
else
  "$venv_python" -m pip install --requirement "$skill_dir/requirements.txt"
fi

"$venv_python" -m playwright install chromium
"$venv_python" "$script_dir/preflight_runtime.py"

echo "runtime-ready: $venv_python"
