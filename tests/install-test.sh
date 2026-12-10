#!/usr/bin/env bash
# Test publication and update behavior with a fake Maven build, no Minecraft server.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/project/src/main/resources" "$tmp/plugins" "$tmp/bin"
cp "$root/install.sh" "$tmp/project/"
cp "$root/src/main/resources/config.yml" "$tmp/project/src/main/resources/"
cat > "$tmp/bin/docker" <<'STUB'
#!/usr/bin/env bash
set -e
rm -rf target
mkdir target
printf '%s' "$TEST_BUILD" > target/better-connections-test.jar
STUB
chmod +x "$tmp/bin/docker"
export PATH="$tmp/bin:$PATH"
cd "$tmp/project"
export TEST_BUILD=first
./install.sh --plugins-dir "$tmp/plugins" --world testworld
grep -Fx 'worlds: ["testworld"]' "$tmp/plugins/BetterConnections/config.yml"
test "$(cat "$tmp/plugins/BetterConnections.jar")" = first
export TEST_BUILD=second
./install.sh --plugins-dir "$tmp/plugins" --world ignored
test "$(cat "$tmp/plugins/BetterConnections.jar")" = first
test "$(cat "$tmp/plugins/update/BetterConnections.jar")" = second
grep -Fx 'worlds: ["testworld"]' "$tmp/plugins/BetterConnections/config.yml"
test "$(find .backups -name BetterConnections.jar -type f | wc -l)" -eq 1
export TEST_BUILD=first
./install.sh --plugins-dir "$tmp/plugins"
test "$(cat "$tmp/plugins/update/BetterConnections.jar")" = first
cp "$tmp/plugins/BetterConnections.jar" "$tmp/plugins/better-connections-old.jar"
if ./install.sh --plugins-dir "$tmp/plugins"; then
  echo 'Expected duplicate JAR rejection' >&2; exit 1
fi
echo 'Installer checks passed.'
