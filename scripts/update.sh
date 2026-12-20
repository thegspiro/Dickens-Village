#!/bin/sh
# Update a Docker Compose install that is a git clone of this repository to the
# newest commit on main, once every GitHub check has passed on it. Meant to run
# every night from cron or Unraid's User Scripts plugin, for example at 3 AM:
#
#   /mnt/user/appdata/dickens-village/scripts/update.sh /mnt/user/backups/dickens-village
#
# It can be run from any folder: it works on the clone it lives in. Each run:
#   1. stops if another update is running, the clone is not on main, a tracked
#      file was changed by hand, or the clone has commits that are not on GitHub
#   2. fetches main from GitHub, and stops if there is nothing new
#   3. asks GitHub whether every check passed on the new commit. If they are
#      still running, failed, or have not started, it tries again next run.
#   4. backs up with scripts/backup.sh into BACKUP_DIR (default: backups/ in
#      the clone); if the backup fails, nothing is changed
#   5. moves the clone to the new commit and rebuilds the image; if the build
#      fails, the code is put back and the running app is never touched
#   6. restarts the app (pending migrations run on start, as always) and waits
#      for /healthz. If the app does not come up, the previous version is built
#      and started again. Database changes the new version made are not undone:
#      restore the backup from step 4 if you need to. The next run tries again.
#
# Settings (environment variables):
#   DOCKER_COMPOSE         the compose command (default: "docker compose")
#   UPDATE_BRANCH          the branch to follow (default: main)
#   UPDATE_GITHUB_REPO     owner/name on GitHub (default: read from the origin remote)
#   UPDATE_HEALTH_TIMEOUT  seconds to wait for the app to come up (default: 300)
#   KEEP                   passed to backup.sh: keep only this many newest backups
#
# Exit status: 0 when up to date, updated, or waiting for GitHub's checks;
# 1 when something needs your attention (the log says what).
#
# POSIX sh only. Needs git, curl and Docker Compose on the host. GitHub is asked
# without a token, so the repository must be public.
set -eu

COMPOSE="${DOCKER_COMPOSE:-docker compose}"

# Reads GitHub's check-runs answer on stdin and prints one line: "passed N",
# "pending NAMES", "failed NAMES" or "none". Runs in the app container, so the
# host needs no Python. (No single quotes in here: it is a single-quoted string.)
CHECKS_PY='
import json, sys
data = json.load(sys.stdin)
runs = data["check_runs"]
def name(run):
    return "".join(c if c.isprintable() else "?" for c in str(run.get("name")))
done_ok = ("success", "neutral", "skipped")
failed = [name(r) for r in runs if r.get("status") == "completed" and r.get("conclusion") not in done_ok]
pending = [name(r) for r in runs if r.get("status") != "completed"]
if data.get("total_count", len(runs)) > len(runs):
    print("failed (more than %d checks, so not all of them could be read)" % len(runs))
elif not runs:
    print("none")
elif failed:
    print("failed " + ", ".join(failed))
elif pending:
    print("pending " + ", ".join(pending))
else:
    print("passed %d" % len(runs))
'

# The container's own health check (see the Dockerfile).
HEALTH_PY="import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
fail() { log "ERROR: $*" >&2; exit 1; }
short() { git rev-parse --short "$1"; }

# A folder in .git marks a running update. A lock whose process is gone (the
# server rebooted mid-update) is cleared; one without a pid is left alone.
take_lock() {
  if mkdir -- "$lock" 2>/dev/null; then
    echo "$$" > "$lock/pid"
    return 0
  fi
  pid=$(cat -- "$lock/pid" 2>/dev/null || true)
  case "$pid" in
    ''|*[!0-9]*) fail "Another update seems to be starting ($lock exists). If no update is running, remove that folder." ;;
  esac
  if kill -0 "$pid" 2>/dev/null; then
    fail "Another update (process $pid) is running."
  fi
  log "Clearing the lock left by an update that stopped (process $pid)."
  rm -rf -- "$lock"
  mkdir -- "$lock" 2>/dev/null || fail "Another update started just now."
  echo "$$" > "$lock/pid"
}

github_repo() {
  repo=${UPDATE_GITHUB_REPO:-}
  if [ -z "$repo" ]; then
    url=$(git config --get remote.origin.url) || fail "The clone has no origin remote; set UPDATE_GITHUB_REPO=owner/name."
    # The URL is never printed: it may hold a password.
    case "$url" in
      https://github.com/*) repo=${url#https://github.com/} ;;
      git@github.com:*) repo=${url#git@github.com:} ;;
      ssh://git@github.com/*) repo=${url#ssh://git@github.com/} ;;
      *) fail "The origin remote is not a github.com URL; set UPDATE_GITHUB_REPO=owner/name." ;;
    esac
    repo=${repo%/}
    repo=${repo%.git}
  fi
  case "$repo" in
    */*/* | /* | */ | *[!A-Za-z0-9._/-]* | ./* | ../* | */. | */..) fail "Not a GitHub owner/name: $repo" ;;
    */*) ;;
    *) fail "Not a GitHub owner/name: $repo" ;;
  esac
}

# Sets verdict to "passed N", "pending ...", "failed ..." or "none" for commit $1.
github_checks() {
  checks="$lock/checks.json"
  curl -fsSL --max-time 30 -A "dickens-village-update" \
    -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28" \
    -o "$checks" "https://api.github.com/repos/$repo/commits/$1/check-runs?per_page=100" \
    || fail "Could not ask GitHub about $(short "$1") (no network, or is $repo private?)."
  # shellcheck disable=SC2086  # $COMPOSE may be two words
  verdict=$($COMPOSE exec -T app python -I -c "$CHECKS_PY" < "$checks") \
    || fail "Could not read GitHub's answer about its checks (is the app container running?)."
}

# Back up into $1 with scripts/backup.sh. Sets backup_path.
backup() {
  if sh scripts/backup.sh "$1" > "$lock/backup.log" 2>&1; then backed_up=yes; else backed_up=no; fi
  while IFS= read -r line; do log "  $line"; done < "$lock/backup.log"
  [ "$backed_up" = yes ] || fail "The backup failed, so nothing was updated."
  backup_path=$(sed -n 's/^Backup written to //p' "$lock/backup.log" | tail -n 1)
}

# Wait up to $health_timeout seconds for /healthz to answer inside the app container.
wait_healthy() {
  waited=0
  while :; do
    # shellcheck disable=SC2086
    if $COMPOSE exec -T app python -c "$HEALTH_PY" >/dev/null 2>&1 </dev/null; then
      return 0
    fi
    [ "$waited" -lt "$health_timeout" ] || return 1
    sleep 2
    waited=$((waited + 2))
  done
}

# Start the image just built and wait for it to answer. Returns 0 if healthy.
start_and_check() {
  # shellcheck disable=SC2086
  $COMPOSE up -d || return 1
  log "Waiting up to ${health_timeout}s for the app to answer /healthz..."
  wait_healthy
}

put_code_back() {
  git reset -q --keep "$old" \
    || fail "$1 Could not put the code back to $(short "$old"): run 'git reset --keep $old' in $root."
}

main() {
  caller_dir=$(pwd)
  case "$#" in
    0) dest= ;;
    1) dest=$1 ;;
    *) fail "Usage: update.sh [BACKUP_DIR]" ;;
  esac

  health_timeout=${UPDATE_HEALTH_TIMEOUT-300}
  case "$health_timeout" in
    ''|*[!0-9]*) fail "UPDATE_HEALTH_TIMEOUT must be a whole number of seconds" ;;
  esac
  health_timeout=$(printf '%s\n' "$health_timeout" | sed 's/^0*//')  # "010" -> 10 (not octal)
  health_timeout=${health_timeout:-0}

  root=$(cd -- "$(dirname -- "$0")/.." && pwd -P) || fail "Can't find the install folder."
  cd -- "$root"
  [ -f docker-compose.yml ] || fail "$root has no docker-compose.yml: run the update.sh inside your install."
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 \
    || fail "$root is not a git clone. Install with git clone to use automatic updates."

  branch=$(git check-ref-format --branch "${UPDATE_BRANCH:-main}" 2>/dev/null) \
    || fail "UPDATE_BRANCH is not a branch name: ${UPDATE_BRANCH:-main}"
  github_repo
  if [ -z "$dest" ]; then
    dest="$root/backups"
  else
    case "$dest" in /*) ;; *) dest="$caller_dir/$dest" ;; esac
  fi

  lock="$(git rev-parse --absolute-git-dir)/dickens-update.lock"
  take_lock
  trap 'rm -rf -- "$lock"' EXIT
  trap 'exit 1' INT TERM HUP

  current=$(git symbolic-ref --quiet --short HEAD) \
    || fail "The clone is not on a branch; check out $branch first."
  [ "$current" = "$branch" ] || fail "The clone is on branch $current, not $branch. Not updating."
  if ! git diff --quiet HEAD -- || ! git diff --cached --quiet --; then
    fail "Tracked files in $root have local changes (see git status). Not updating."
  fi

  log "Checking GitHub for a newer $branch..."
  git fetch --quiet origin "refs/heads/$branch" || fail "Could not fetch $branch from GitHub."
  old=$(git rev-parse --verify HEAD)
  new=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
  if [ "$new" = "$old" ]; then
    log "Already up to date ($(short "$old"))."
    return 0
  fi
  git merge-base --is-ancestor "$old" "$new" \
    || fail "The clone has commits that are not on GitHub's $branch. Not updating."

  log "GitHub has a newer version: $(short "$new") (running $(short "$old")). Checking its tests..."
  github_checks "$new"
  case "$verdict" in
    "passed "*) log "All ${verdict#passed } checks passed on $(short "$new")." ;;
    "pending "*) log "Not updating yet: checks are still running on $(short "$new") (${verdict#pending }). Trying again next time."; return 0 ;;
    "failed "*) log "Not updating: checks failed on $(short "$new") (${verdict#failed }). Waiting for a newer version."; return 0 ;;
    none) log "Not updating yet: GitHub has no checks for $(short "$new"). Trying again next time."; return 0 ;;
    *) fail "Unexpected answer about GitHub's checks: $verdict" ;;
  esac

  log "Backing up before updating..."
  backup "$dest"

  git merge --ff-only -q "$new" \
    || fail "Could not move the clone to $(short "$new") (see git's message above). Nothing was updated."
  log "Changes in this update:"
  git log --format='%h %s' -n 20 "$old..$new" | while IFS= read -r line; do log "  $line"; done

  log "Building $(short "$new")..."
  # shellcheck disable=SC2086
  if ! $COMPOSE build; then
    put_code_back "The build failed."
    fail "The build failed, so nothing was updated: still running $(short "$old")."
  fi

  log "Starting $(short "$new")..."
  if start_and_check; then
    log "Updated $(short "$old") -> $(short "$new"). The backup from before the update is in $backup_path."
    return 0
  fi

  log "$(short "$new") did not come up. Rolling back to $(short "$old")..." >&2
  put_code_back "$(short "$new") did not come up."
  log "Building and starting $(short "$old") again..."
  # shellcheck disable=SC2086
  if $COMPOSE build && start_and_check; then
    fail "Rolled back to $(short "$old"): $(short "$new") did not come up (see docker compose logs app). If it changed the database, that change is not undone; the backup from before the update is in $backup_path. The next run tries again."
  fi
  fail "The previous version did not come up either. See docker compose logs app; the backup from before the update is in $backup_path."
}

# Everything above is a function, so the shell has read the whole script before
# an update replaces this file.
main "$@"; exit $?
