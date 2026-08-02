#!/usr/bin/env bash
set -euo pipefail

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cache_root="${XDG_CACHE_HOME:-${HOME:?HOME must be set}/.cache}"
venv_dir="${GOOGLE_FLIGHTS_VENV:-$cache_root/google-flights-search/venv}"
venv_python="$venv_dir/bin/python"

if [[ ! -x "$venv_python" ]]; then
  echo "runtime-error: isolated Python is missing at $venv_python" >&2
  echo "run once: $script_dir/bootstrap_runtime.sh" >&2
  exit 10
fi

dry_run=false
for argument in "$@"; do
  if [[ "$argument" == "--dry-run" ]]; then
    dry_run=true
    break
  fi
done

if [[ "$dry_run" == false ]]; then
  "$venv_python" "$script_dir/preflight_runtime.py"
fi
exec "$venv_python" "$script_dir/google_flights.py" "$@"
