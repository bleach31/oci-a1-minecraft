#!/usr/bin/env bash
set -Eeuo pipefail
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
script="${repo_root}/scripts/update-bedrock.sh"
grep -Fq 'ALLOW_ADDON_BDS_UPDATE:-0' "${script}"
grep -Fq 'return 3' "${script}"
# shellcheck disable=SC2016 # Matching literal shell source, not expanding it.
grep -Fq 'addon_count=$(list_custom_packs | tr -cd' "${script}"
grep -Fq 'check_addon_gate' "${script}"
# shellcheck disable=SC2016 # Matching literal shell source, not expanding it.
grep -Fq 'world_pack_count=$(count_world_packs)' "${script}"
python3 -m json.tool "${repo_root}/config/addons.lock.json" >/dev/null
echo "Addon update safety checks passed."
