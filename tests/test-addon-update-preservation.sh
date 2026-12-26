#!/usr/bin/env bash
set -Eeuo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
updater="${script_dir}/../scripts/update-bedrock.sh"
for path in behavior_packs resource_packs; do
  grep -Eq "for path in .*\\b${path}\\b" "${updater}" || {
    echo "BDS updater does not preserve ${path}" >&2
    exit 1
  }
done
echo "Addon directories preserved by BDS update copy list."
