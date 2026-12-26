#!/usr/bin/env bash
set -Eeuo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
updater="${script_dir}/../scripts/update-bedrock.sh"
# Copying whole pack directories would overwrite the new release's vanilla
# packs with the old ones.
if grep -Eq 'for path in .*behavior_packs' "${updater}"; then
  echo "BDS updater must not copy whole pack directories (vanilla overwrite)" >&2
  exit 1
fi
# Exercise the real detection functions against a fixture tree.
fixture=$(mktemp -d)
trap 'rm -rf "${fixture}"' EXIT
mkdir -p "${fixture}/server/behavior_packs/vanilla" \
  "${fixture}/server/behavior_packs/vanilla_1.21" \
  "${fixture}/server/behavior_packs/chemistry" \
  "${fixture}/server/behavior_packs/Simmerfield_BP" \
  "${fixture}/server/behavior_packs/11111111-1111-1111-1111-111111111111" \
  "${fixture}/server/resource_packs/vanilla" \
  "${fixture}/server/resource_packs/Reelbrook_RP" \
  "${fixture}/server/worlds/MyWorld/behavior_packs/WorldPack"
# The sourced functions use this variable dynamically through eval.
# shellcheck disable=SC2034
server_dir="${fixture}/server"
# shellcheck disable=SC1090
eval "$(sed -n '/^is_vanilla_pack()/,/^}/p; /^list_custom_packs()/,/^}/p; /^count_world_packs()/,/^}/p' "${updater}")"
found=$(list_custom_packs | tr '\0' '\n' | sed "s|${fixture}/server/||" | sort | tr '\n' ' ')
expected="behavior_packs/11111111-1111-1111-1111-111111111111 behavior_packs/Simmerfield_BP resource_packs/Reelbrook_RP "
if [[ ${found} != "${expected}" ]]; then
  echo "custom pack detection mismatch: got '${found}'" >&2
  exit 1
fi
if [[ $(count_world_packs) -ne 1 ]]; then
  echo "world pack count mismatch" >&2
  exit 1
fi
echo "Custom (incl. named) packs preserved; vanilla untouched; world packs gated."
