#!/usr/bin/env bash
set -Eeuo pipefail
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
script="${repo_root}/scripts/update-bedrock.sh"
grep -Fq 'ALLOW_ADDON_BDS_UPDATE:-0' "${script}"
grep -Fq 'exit 3' "${script}"
# The HOLD must count only UUID-named staged packs, not Mojang's bundled
# vanilla packs, or every update would be held even with no add-ons.
grep -Fq 'addon_count=$(list_custom_packs | wc -l)' "${script}"
python3 -m json.tool "${repo_root}/config/addons.lock.json" >/dev/null
echo "Addon update safety checks passed."
