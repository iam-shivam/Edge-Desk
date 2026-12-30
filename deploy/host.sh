#!/bin/bash
# Invoked by the one-purpose SSM document. Application code never runs as root.
set -euo pipefail
umask 077
cd /opt/edge-manager
source ./settings
exec 9>/run/edge-manager.lock
flock -n 9 || exit 75
ROOT=/var/lib/edge-paper
manager() {
  runuser -u edgepaper -- /usr/bin/python3.11 -I -B /opt/edge-manager/release.py "$@"
}
status() {
  manager status --root "$ROOT"
}
slot() {
  status | python3.11 -I -c 'import json,sys; print((json.load(sys.stdin)["active"] or {}).get("slot","empty"))'
}
ready() {
  local current=$1
  for _ in {1..60}; do
    if curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8788/api/v1/ops/deployments 2>/dev/null |
      python3.11 -I -c 'import json,sys; sys.exit(json.load(sys.stdin)["active"]["slot"]!=sys.argv[1])' "$current" 2>/dev/null &&
      curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8788/api/v1/paper/reconcile 2>/dev/null |
      python3.11 -I -c 'import json,sys; sys.exit(json.load(sys.stdin)["ok"] is not True)' 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}
if [[ "$SSM_Action" == status ]]; then status; exit 0; fi
[[ "$SSM_Expected" =~ ^(empty|[a-f0-9]{32})$ ]]
old=$(slot)
[[ "$old" == "$SSM_Expected" ]] || { echo 'Refresh the expected slot.' >&2; exit 1; }
case "$SSM_Action" in
  deploy)
    [[ "$SSM_Digest" =~ ^[a-f0-9]{64}$ && "$SSM_Commit" =~ ^[a-f0-9]{40}$ ]]
    file=$(mktemp /run/edge-bundle.XXXXXXXX)
    trap 'rm -f -- "$file"' EXIT
    aws s3api get-object --region "$REGION" --bucket "$BUCKET" --key "packages/$SSM_Digest.zip" "$file" >/dev/null
    printf '%s  %s\n' "$SSM_Digest" "$file" | sha256sum --check --status
    chgrp edgepaper "$file"
    chmod 0640 "$file"
    operation=(deploy --bundle "$file" --sha256 "$SSM_Digest" --commit "$SSM_Commit" --isolated)
    ;;
  rollback)
    [[ "$old" != empty ]]
    operation=(rollback)
    ;;
  *) exit 2 ;;
esac
systemctl stop edgedesk.service
if ! manager "${operation[@]}" --root "$ROOT" --expected "$old" >/dev/null; then
  if [[ "$old" != empty ]]; then systemctl start edgedesk.service; fi
  exit 1
fi
selected=$(slot)
if systemctl enable --now edgedesk.service >/dev/null && ready "$selected"; then
  status
  exit 0
fi
systemctl stop edgedesk.service
if [[ "$old" != empty && "$old" != "$selected" ]]; then
  manager rollback --root "$ROOT" --expected "$selected" >/dev/null
  systemctl start edgedesk.service
  ready "$(slot)"
fi
echo 'Service readiness failed. Inspect the release journal and service state.' >&2
exit 1
