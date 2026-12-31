#!/usr/bin/env bash
set -Eeuo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
rendered_properties=$(mktemp)
trap 'rm -f "${rendered_properties}"' EXIT

while IFS= read -r script; do
  bash -n "${script}"
done < <(find "${repo_root}/scripts" "${repo_root}/tests" -maxdepth 1 \
  -type f -name '*.sh' -print | sort)

python3 -m py_compile "${repo_root}/monitor/monitor.py"
PUBLIC_IP=203.0.113.10 SERVER_NAME='Public Test Server' \
  "${repo_root}/scripts/render-server-properties.sh" \
  "${repo_root}/config/server.properties" "${rendered_properties}"
grep -qx 'server-name=Public Test Server' "${rendered_properties}"
grep -qx 'server-public-ip=203.0.113.10' "${rendered_properties}"
grep -qx 'server-udp-ports=32000-32015' "${rendered_properties}"
[[ $(grep -c '^server-udp-ports=' "${rendered_properties}") -eq 1 ]]
if grep -q '^server-udp-ports=[0-9].*:' "${rendered_properties}"; then
  echo "server-udp-ports must not contain an address or port mapping" >&2
  exit 1
fi
# shellcheck source=config/versions.env
source "${repo_root}/config/versions.env"
box64_path="/opt/minecraft/box64-${BOX64_VERSION#v}/box64"
grep -Fxq "ExecStart=${box64_path} /opt/minecraft/server/bedrock_server" "${repo_root}/systemd/minecraft.service"
for script in install-service.sh update-bedrock.sh; do
  grep -Fxq "test -x ${box64_path}" "${repo_root}/scripts/${script}"
done
grep -Fxq 'Environment=BOX64_DYNAREC_STRONGMEM=2' "${repo_root}/systemd/minecraft.service"
grep -Fq 'BOX64_DYNAREC_BIGBLOCK=0' "${repo_root}/systemd/minecraft.service"
grep -Fq 'ExecStartPost=/usr/local/sbin/check-minecraft-bedrock-listener' \
  "${repo_root}/systemd/minecraft.service"
bash -n "${repo_root}/scripts/check-minecraft-bedrock-listener"
PYTHONPATH="${repo_root}/monitor" python3 -m unittest discover \
  -s "${repo_root}/tests"

if command -v node >/dev/null 2>&1; then
  node --check "${repo_root}/monitor/web/app.js"
else
  echo "node is not installed; JavaScript syntax check skipped."
fi

if command -v shellcheck >/dev/null 2>&1; then
  find "${repo_root}/scripts" "${repo_root}/tests" -maxdepth 1 \
    -type f -name '*.sh' -print0 \
    | sort -z \
    | xargs -0 shellcheck -x
else
  echo "shellcheck is not installed; skipped."
fi

"${repo_root}/tests/test-addon-update-preservation.sh"
"${repo_root}/tests/test-addon-update-gate.sh"
echo "Checks passed."
