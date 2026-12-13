#!/usr/bin/env bash
set -euo pipefail

python_version=${1:?Python version is required}
venv_dir="$RUNNER_TEMP/tigrcorn-venv"

# Some self-hosted images lack uv. Keep the fallback private to this job.
if ! command -v uv >/dev/null 2>&1; then
  case "$(uname -m)" in
    x86_64) digest=f29c3e94ffabd7e6f3ba521dba169a9b7ec12100bf3257087f0f24f6123f3645 ;;
    aarch64) digest=229e194255c7958d86d56e8790d969a6f74736592133f0dfd0076f754c642c1d ;;
    *) echo "No pinned uv build for $(uname -m)" >&2; exit 1 ;;
  esac
  tool_dir=$(mktemp -d "$RUNNER_TEMP/tigrcorn-uv.XXXXXX")
  package="uv-$(uname -m)-unknown-linux-gnu"
  curl --fail --silent --show-error --location --retry 3 --max-time 90 \
    "https://github.com/astral-sh/uv/releases/download/0.13.6/$package.tar.gz" \
    -o "$tool_dir/uv.tar.gz"
  printf '%s  %s\n' "$digest" "$tool_dir/uv.tar.gz" | sha256sum --check -
  tar -xzf "$tool_dir/uv.tar.gz" -C "$tool_dir" --strip-components=1 "$package/uv"
  export PATH="$tool_dir:$PATH"
fi

uv venv --managed-python --python "$python_version" --seed "$venv_dir"
echo "$venv_dir/bin" >> "$GITHUB_PATH"
