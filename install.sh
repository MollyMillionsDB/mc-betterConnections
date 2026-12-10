#!/usr/bin/env bash
# Build tested code and install or stage it using Paper's normal update mechanism.
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
plugins_dir=""
world=""
update_folder=update
usage() {
  cat <<'HELP'
Usage: ./install.sh --plugins-dir PATH [--world WORLD] [--update-folder NAME]

Build with Maven in Java 25 (Docker when available), run tests, and install.
--world sets the initial test world ONLY when config.yml does not yet exist.
Existing plugins are staged for the next restart, never overwritten live.
The server is not restarted by this script.
HELP
}
while (($#)); do
  case "$1" in
    --plugins-dir|--world|--update-folder)
      (($# >= 2)) || { usage >&2; exit 2; }
      case "$1" in
        --plugins-dir) plugins_dir="$2";;
        --world) world="$2";;
        --update-folder) update_folder="$2";;
      esac
      shift 2;;
    -h|--help) usage; exit 0;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2;;
  esac
done
[[ -n "$plugins_dir" && -d "$plugins_dir" ]] || { echo "Specify an existing plugins directory." >&2; exit 2; }
plugins_dir="$(cd -- "$plugins_dir" && pwd -P)"
[[ -w "$plugins_dir" ]] || { echo "Plugins directory is not writable." >&2; exit 1; }
[[ "$update_folder" =~ ^[a-zA-Z0-9_-]+$ ]] || { echo "Invalid update folder name." >&2; exit 2; }
[[ -z "$world" || "$world" =~ ^[a-zA-Z0-9_.-]+$ ]] || { echo "Invalid world name (edit config.yml for other names)." >&2; exit 2; }

shopt -s nullglob nocaseglob
existing=("$plugins_dir"/better-connections*.jar "$plugins_dir"/betterconnections*.jar)
shopt -u nocaseglob
if (( ${#existing[@]} > 1 )); then
  printf 'Multiple BetterConnections JARs found; resolve before installing:\n%s\n' "${existing[@]}" >&2
  exit 1
fi

cd -- "$root"
if command -v docker >/dev/null 2>&1; then
  mkdir -p .maven-cache
  docker run --rm --cpus=1 --memory=1g \
    --user "$(id -u):$(id -g)" \
    -e MAVEN_CONFIG=/maven-cache -e MAVEN_OPTS=-Xmx512m \
    -v "$root:/workspace" -v "$root/.maven-cache:/maven-cache" \
    -w /workspace maven:3.9.11-eclipse-temurin-25 \
    mvn -B -Dmaven.repo.local=/maven-cache clean verify
elif command -v mvn >/dev/null 2>&1; then
  mvn -B clean verify
else
  echo "Docker or Maven with Java 25 is required." >&2; exit 1
fi
jars=(target/better-connections-*.jar)
if (( ${#jars[@]} != 1 )) || [[ ! -s "${jars[0]}" ]]; then
  echo "Build did not produce exactly one expected JAR." >&2; exit 1
fi
jar="${jars[0]}"

# Existing configuration is never modified. The default enables no worlds.
conf="$plugins_dir/BetterConnections/config.yml"
if [[ ! -e "$conf" ]]; then
  mkdir -p -- "$(dirname -- "$conf")"
  if [[ -n "$world" ]]; then
    sed "s/^worlds: \[\]$/worlds: [\"$world\"]/" src/main/resources/config.yml > "$conf"
  else
    cp -- src/main/resources/config.yml "$conf"
  fi
elif [[ -n "$world" ]]; then
  echo "Existing config preserved; --world only affects initial installation."
fi

if (( ${#existing[@]} == 1 )); then
  active="${existing[0]}"
  destination="$plugins_dir/$update_folder/${active##*/}"
  if cmp -s -- "$jar" "$active" && { [[ ! -e "$destination" ]] || cmp -s -- "$jar" "$destination"; }; then
    echo "The installed JAR already matches this build. No change staged."
    exit 0
  fi
  mkdir -p -- "$root/.backups" "$plugins_dir/$update_folder"
  backup="$(mktemp -d "$root/.backups/$(date -u +%Y%m%dT%H%M%SZ).XXXXXX")"
  cp -p -- "$active" "$backup/"
  cp -p -- "$conf" "$backup/"
  if [[ -f "$destination" ]]; then
    cp -p -- "$destination" "$backup/pending-${active##*/}"
  fi
  echo "Backup: $backup"
else
  destination="$plugins_dir/BetterConnections.jar"
fi

# Atomic publication; a temporary non-JAR name will not be seen as a plugin.
tmp="$(mktemp "$(dirname -- "$destination")/.better-connections.XXXXXX")"
trap 'rm -f -- "$tmp"' EXIT
cp -- "$jar" "$tmp"
chmod 0644 "$tmp"
mv -f -- "$tmp" "$destination"
echo "Installed/staged: $destination"
echo "SHA-256: $(sha256sum "$destination" | cut -d ' ' -f1)"
echo "Restart Paper normally when ready. No server restart performed."
