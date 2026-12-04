#!/usr/bin/env bash
set -euo pipefail

python_version=${1:?Python version is required}
venv_dir="$RUNNER_TEMP/tigrcorn-venv"

uv venv --managed-python --python "$python_version" --seed "$venv_dir"
echo "$venv_dir/bin" >> "$GITHUB_PATH"
