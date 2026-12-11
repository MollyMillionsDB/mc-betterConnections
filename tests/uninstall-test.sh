#!/usr/bin/env bash
# Reject a running or uninspectable container; verify forwarding using a stub.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir "$tmp/bin"
cat > "$tmp/bin/docker" <<'STUB'
#!/usr/bin/env bash
[[ "$1" == inspect && "$2" == --format && "$4" == test-container ]]
if [[ "$TEST_STATUS" == error ]]; then exit 1; fi
printf '%s\n' "$TEST_STATUS"
STUB
cat > "$tmp/bin/python3" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$@" > "$TEST_LOG"
STUB
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH" TEST_LOG="$tmp/invoked"
args=(--data-dir "$tmp/data" --container test-container)
for TEST_STATUS in running restarting error; do
  export TEST_STATUS
  if "$root/uninstall.sh" "${args[@]}"; then exit 1; fi
  test ! -e "$TEST_LOG"
done
export TEST_STATUS=exited
"$root/uninstall.sh" "${args[@]}"
grep -Fx -- --uninstall "$TEST_LOG"
grep -Fx "$tmp/data/world" "$TEST_LOG"
grep -Fx "$tmp/data/plugins" "$TEST_LOG"
if grep -Fx -- --apply "$TEST_LOG"; then exit 1; fi
if "$root/uninstall.sh" "${args[@]}" --apply; then exit 1; fi
"$root/uninstall.sh" "${args[@]}" --apply --backup-dir "$tmp/backups"
grep -Fx -- --apply "$TEST_LOG"
grep -Fx "$tmp/backups" "$TEST_LOG"
echo 'Uninstall wrapper checks passed.'
