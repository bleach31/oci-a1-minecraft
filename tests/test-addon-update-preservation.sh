#!/usr/bin/env bash
set -Eeuo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
updater="${script_dir}/../scripts/update-bedrock.sh"
# Only UUID-named (operator-staged) packs are preserved; copying the whole
# behavior_packs/resource_packs directories would overwrite the new
# release's vanilla packs with the old ones.
grep -Fq 'list_custom_packs' "${updater}"
if grep -Eq 'for path in .*behavior_packs' "${updater}"; then
  echo "BDS updater must not copy whole pack directories (vanilla overwrite)" >&2
  exit 1
fi
echo "Only UUID-named addon packs are preserved by BDS update."
