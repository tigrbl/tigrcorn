#!/usr/bin/env bash
set -euo pipefail

python_version=${1:?Python version is required}
venv_dir="$RUNNER_TEMP/tigrcorn-venv"

# Some self-hosted images lack uv. Keep the fallback private to this job.
if ! command -v uv >/dev/null 2>&1; then
  case "$(uname -m)" in
    x86_64) digest=c2def3db178ade63933fa15ffc96e882c196ce53e06173dcee05b36c5f6f68f5 ;;
    aarch64) digest=f8e23ec786b18660ade6b033b6191b7e9c283c872eeb8c4531d56a873decf160 ;;
    *) echo "No pinned uv build for $(uname -m)" >&2; exit 1 ;;
  esac
  tool_dir=$(mktemp -d "$RUNNER_TEMP/tigrcorn-uv.XXXXXX")
  package="uv-$(uname -m)-unknown-linux-gnu"
  curl --fail --silent --show-error --location --retry 3 --max-time 90 \
    "https://github.com/astral-sh/uv/releases/download/0.9.18/$package.tar.gz" \
    -o "$tool_dir/uv.tar.gz"
  printf '%s  %s\n' "$digest" "$tool_dir/uv.tar.gz" | sha256sum --check -
  tar -xzf "$tool_dir/uv.tar.gz" -C "$tool_dir" --strip-components=1 "$package/uv"
  export PATH="$tool_dir:$PATH"
fi

uv venv --managed-python --python "$python_version" --seed "$venv_dir"
echo "$venv_dir/bin" >> "$GITHUB_PATH"
