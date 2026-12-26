#!/usr/bin/env bash
set -Eeuo pipefail
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
script="${repo_root}/scripts/update-bedrock.sh"
grep -Fq 'ALLOW_ADDON_BDS_UPDATE:-0' "${script}"
grep -Fq 'exit 3' "${script}"
grep -Fq 'behavior_packs resource_packs' "${script}"
python3 -m json.tool "${repo_root}/config/addons.lock.json" >/dev/null
echo "Addon update safety checks passed."
