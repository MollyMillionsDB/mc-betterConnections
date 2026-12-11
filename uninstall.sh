#!/usr/bin/env bash
# Offline uninstall; dry run by default. Never stops/restarts a running server.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
data=""
backup=""
apply=0
update=update
container=""
usage() {
  cat <<'HELP'
Usage: ./uninstall.sh --data-dir PATH --container NAME [--apply --backup-dir PATH]
       [--update-folder NAME]

Stop the Minecraft container before running, even for dry runs.
By default the tool only scans. --apply requires an external backup directory.
Repairs matching BetterConnections states in all dimensions under DATA/world,
then archives active and staged BetterConnections JARs. Configuration is retained.
Never restarts the server. Requires Linux, Python 3.10+ and Docker.
HELP
}
while (($#)); do
  case "$1" in
    --data-dir|--backup-dir|--container|--update-folder)
      (($# >= 2)) || { usage >&2; exit 2; }
      case "$1" in
        --data-dir) data="$2";;
        --backup-dir) backup="$2";;
        --container) container="$2";;
        --update-folder) update="$2";;
      esac
      shift 2;;
    --apply) apply=1; shift;;
    -h|--help) usage; exit 0;;
    *) usage >&2; exit 2;;
  esac
done
[[ -n "$data" && -n "$container" ]] || { usage >&2; exit 2; }
[[ "$(docker inspect --format '{{.State.Status}}' "$container")" =~ ^(exited|created)$ ]] || {
  echo "Minecraft container must be stopped before uninstalling." >&2; exit 1;
}
args=(--world "$data/world" --plugins "$data/plugins" --uninstall --update-folder "$update")
if (( apply )); then
  [[ -n "$backup" ]] || { usage >&2; exit 2; }
  args+=(--apply --backup-dir "$backup")
elif [[ -n "$backup" ]]; then
  usage >&2; exit 2
fi
exec python3 "$root/tools/recover_connections.py" "${args[@]}"
