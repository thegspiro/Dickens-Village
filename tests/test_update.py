"""scripts/update.sh, run in a real git clone against stand-ins for Docker and GitHub.

Each test builds a bare "GitHub" repository and an install cloned from it that
holds the real scripts/update.sh and scripts/backup.sh. A stand-in for
`docker compose` records its arguments and plays the containers: it remembers
which commit the image was built from and which one the app container runs,
and can be told to fail the build or the health check for given commits. A
stand-in for `curl`, first on PATH, answers GitHub's check-runs request from a
file. Every test runs under each POSIX shell available (dash, bash --posix, sh).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / "scripts"
GITHUB_URL = "https://github.com/thegspiro/dickens-village.git"
PASSED = [("Python tests", "completed", "success"), ("Browser tests", "completed", "success"),
          ("JavaScript tests", "completed", "success"), ("Docker image builds", "completed", "success")]

FAKE_COMPOSE = r"""#!/bin/sh
# Stand-in for `docker compose`: records its arguments (one line per call) and
# plays the containers.
{ printf '%s' "$*" | tr '\n' ' '; echo; } >> "$FAKE_LOG"
state="$FAKE_STATE"
in_list() { for x in $2; do [ "$x" = "$1" ] && return 0; done; return 1; }
# FAKE_KILL_AT: send SIGTERM to the running update.sh (its pid is in the lock)
# when a call starts with this text, as Ctrl-C or a shutdown would.
if [ -n "${FAKE_KILL_AT:-}" ]; then
  case "$*" in "$FAKE_KILL_AT"*) kill -TERM "$(cat "$FAKE_LOCK/pid")" ;; esac
fi
case "$1" in
  build)
    sha=$(git rev-parse HEAD) || exit 70
    # FAKE_STUCK_INDEX: leave git's index locked, so putting the code back fails.
    if [ -n "${FAKE_STUCK_INDEX:-}" ]; then : > .git/index.lock; fi
    if in_list "$sha" "${FAKE_BUILD_FAIL:-}"; then echo "fake build failed" >&2; exit 1; fi
    printf '%s\n' "$sha" > "$state/built"
    exit 0 ;;
  up)
    [ "$2" = -d ] || { echo "unexpected: $*" >&2; exit 64; }
    if in_list "$(cat "$state/built")" "${FAKE_UP_FAIL:-}"; then echo "fake up failed" >&2; exit 1; fi
    cp "$state/built" "$state/running"
    exit 0 ;;
  exec) ;;
  *) echo "unexpected: $*" >&2; exit 64 ;;
esac
[ "$2" = -T ] || { echo "unexpected: $*" >&2; exit 64; }
service=$3
shift 3
case "$service" in
  db)
    if [ -n "${FAKE_DB_FAIL:-}" ]; then echo "-- partial"; exit 2; fi
    echo "CREATE TABLE items (id INT);"
    echo "-- Dump completed on 2026-12-20 03:00:00" ;;
  app)
    case "$1" in
      tar) (cd "$FAKE_UPLOADS" && tar -cf - .) ;;
      python)
        shift
        case "$*" in
          *healthz*)
            probes=$(( $(cat "$state/probes" 2>/dev/null || echo 0) + 1 ))
            echo "$probes" > "$state/probes"
            if [ "$probes" -le "${FAKE_HEALTHY_AFTER:-0}" ]; then exit 1; fi
            if in_list "$(cat "$state/running")" "${FAKE_UNHEALTHY:-}"; then
              sleep "${FAKE_PROBE_DELAY:-0}"  # a /healthz that hangs until its timeout
              exit 1
            fi ;;
          *) exec python3 "$@" ;;
        esac ;;
      *) echo "unexpected: $*" >&2; exit 64 ;;
    esac ;;
  *) echo "unknown service $service" >&2; exit 64 ;;
esac
"""

FAKE_CURL = r"""#!/bin/sh
# Stand-in for curl: records its arguments and answers from $FAKE_CHECKS.
printf '%s\n' "$*" >> "$FAKE_CURL_LOG"
if [ -n "${FAKE_CURL_FAIL:-}" ]; then echo "curl: (6) Could not resolve host: api.github.com" >&2; exit 6; fi
out=-
while [ "$#" -gt 0 ]; do
  case "$1" in -o) out=$2; shift 2 ;; *) shift ;; esac
done
if [ "$out" = - ]; then cat "$FAKE_CHECKS"; else cat "$FAKE_CHECKS" > "$out"; fi
"""

SHELLS = [s for s in (["dash"], ["bash", "--posix"], ["sh"]) if shutil.which(s[0])]
pytestmark = pytest.mark.skipif(not SHELLS or not shutil.which("git"), reason="needs a POSIX sh and git")


def git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    return env


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=git_env()).stdout.strip()


class Install:
    """A GitHub stand-in, an install cloned from it, and the fakes the script talks to."""

    def __init__(self, tmp: Path, shell: list[str]) -> None:
        self.tmp = tmp
        self.shell = shell
        self.upstream = tmp / "upstream.git"
        self.seed = tmp / "seed"
        self.clone = tmp / "clone"
        self.bin = tmp / "bin"
        self.state = tmp / "state"
        self.uploads = tmp / "uploads"
        self.checks = tmp / "checks.json"
        self.compose_log = tmp / "compose.log"
        self.curl_log = tmp / "curl.log"
        for d in (self.bin, self.state, self.uploads):
            d.mkdir()
        (self.uploads / ("a" * 32 + ".jpg")).write_bytes(b"\xff\xd8photo")
        fake = tmp / "fake-compose.sh"
        fake.write_text(FAKE_COMPOSE)
        self.compose = f"sh {fake}"
        curl = self.bin / "curl"
        curl.write_text(FAKE_CURL)
        curl.chmod(0o755)
        self.set_checks(PASSED)

        git(tmp, "init", "-q", "--bare", "-b", "main", str(self.upstream))
        git(tmp, "init", "-q", "-b", "main", str(self.seed))
        (self.seed / "scripts").mkdir()
        for name in ("update.sh", "backup.sh"):
            shutil.copy2(SCRIPTS / name, self.seed / "scripts" / name)
        shutil.copy2(REPO_ROOT / ".gitignore", self.seed / ".gitignore")
        (self.seed / "docker-compose.yml").write_text("services: {}\n")
        (self.seed / "README.md").write_text("first\n")
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-qm", "First version")
        git(self.seed, "push", "-q", str(self.upstream), "main")
        git(tmp, "clone", "-q", str(self.upstream), str(self.clone))
        # The install's origin is GitHub; git is told to fetch it from the stand-in.
        git(self.clone, "remote", "set-url", "origin", GITHUB_URL)
        git(self.clone, "config", f"url.{self.upstream}.insteadOf", GITHUB_URL)
        (self.clone / ".env").write_text("APP_PORT=8000\n")  # untracked, as in a real install
        for name in ("built", "running"):
            (self.state / name).write_text(self.head() + "\n")

    def publish(self, path: str = "README.md", text: str = "second\n", message: str = "Second version") -> str:
        """Push a new commit to the GitHub stand-in and return its sha."""
        target = self.seed / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-qm", message)
        git(self.seed, "push", "-q", str(self.upstream), "main")
        return git(self.seed, "rev-parse", "HEAD")

    def set_checks(self, runs: list[tuple[str, str, str | None]]) -> None:
        self.checks.write_text(json.dumps({
            "total_count": len(runs),
            "check_runs": [{"name": n, "status": s, "conclusion": c} for n, s, c in runs],
        }))

    def head(self) -> str:
        return git(self.clone, "rev-parse", "HEAD")

    def running(self) -> str:
        return (self.state / "running").read_text().strip()

    def compose_calls(self) -> list[str]:
        return self.compose_log.read_text().splitlines() if self.compose_log.exists() else []

    def curl_calls(self) -> list[str]:
        return self.curl_log.read_text().splitlines() if self.curl_log.exists() else []

    def run(self, *args: str, cwd: Path | None = None, timeout: float = 120,
            **env: str) -> subprocess.CompletedProcess[str]:
        full = {k: v for k, v in git_env().items()
                if k not in ("KEEP", "DOCKER_COMPOSE") and not k.startswith("UPDATE_")}
        full.update({
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "DOCKER_COMPOSE": self.compose,
            "FAKE_LOG": str(self.compose_log), "FAKE_STATE": str(self.state),
            "FAKE_UPLOADS": str(self.uploads), "FAKE_CHECKS": str(self.checks),
            "FAKE_CURL_LOG": str(self.curl_log),
            "FAKE_LOCK": str(self.clone / ".git" / "dickens-update.lock"),
            **env,
        })
        return subprocess.run([*self.shell, str(self.clone / "scripts" / "update.sh"), *args],
                              cwd=cwd or self.tmp, env=full, capture_output=True, text=True, timeout=timeout)


@pytest.fixture(params=SHELLS, ids=lambda s: s[0])
def install(request, tmp_path) -> Install:
    return Install(tmp_path, request.param)


def output(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def deployed(install: Install) -> bool:
    return any(call.split()[0] in ("build", "up") for call in install.compose_calls())


# -- nothing to do, or not safe to update -----------------------------------------


def test_up_to_date_does_nothing(install):
    result = install.run(str(install.tmp / "backups"))
    assert result.returncode == 0, output(result)
    assert "Already up to date" in result.stdout
    assert not install.curl_calls()
    assert not deployed(install)
    assert not (install.tmp / "backups").exists()


def test_every_line_is_timestamped(install):
    result = install.run()
    lines = result.stdout.splitlines()
    assert lines
    for line in lines:
        date, time, _ = line.split(" ", 2)
        assert len(date) == 10 and date[4] == date[7] == "-", line
        assert len(time) == 8 and time[2] == time[5] == ":", line


def test_refuses_local_changes(install):
    install.publish()
    (install.clone / "README.md").write_text("edited by hand\n")
    old = install.head()
    result = install.run()
    assert result.returncode == 1
    assert "local changes" in result.stderr
    assert install.head() == old
    assert not install.curl_calls()
    assert not deployed(install)


def test_refuses_staged_changes(install):
    install.publish()
    (install.clone / "notes.txt").write_text("new file\n")
    git(install.clone, "add", "notes.txt")
    result = install.run()
    assert result.returncode == 1
    assert "local changes" in result.stderr


def test_untracked_files_do_not_block(install):
    (install.clone / "notes.txt").write_text("mine\n")
    result = install.run()
    assert result.returncode == 0, output(result)
    assert "Already up to date" in result.stdout


def test_refuses_other_branch(install):
    install.publish()
    git(install.clone, "checkout", "-q", "-b", "experiment")
    result = install.run()
    assert result.returncode == 1
    assert "experiment" in result.stderr
    assert not install.curl_calls()


def test_refuses_commits_not_on_github(install):
    install.publish()
    (install.clone / "mine.txt").write_text("local\n")
    git(install.clone, "add", "mine.txt")
    git(install.clone, "commit", "-qm", "Local change")
    old = install.head()
    result = install.run()
    assert result.returncode == 1
    assert "not on GitHub" in result.stderr
    assert install.head() == old
    assert not install.curl_calls()


@pytest.mark.parametrize("env, message", [
    ({"UPDATE_BRANCH": "-x"}, "UPDATE_BRANCH"),
    ({"UPDATE_BRANCH": "a b"}, "UPDATE_BRANCH"),
    ({"UPDATE_HEALTH_TIMEOUT": "abc"}, "UPDATE_HEALTH_TIMEOUT"),
    ({"UPDATE_HEALTH_TIMEOUT": ""}, "UPDATE_HEALTH_TIMEOUT"),
    ({"UPDATE_GITHUB_REPO": "a/b/c"}, "owner/name"),
    ({"UPDATE_GITHUB_REPO": "../x"}, "owner/name"),
    ({"UPDATE_GITHUB_REPO": "a b/c"}, "owner/name"),
    ({"KEEP": "abc"}, "KEEP"),
    ({"KEEP": "0"}, "KEEP"),
], ids=["branch-option", "branch-space", "timeout-word", "timeout-empty", "repo-slashes", "repo-dots", "repo-space",
        "keep-word", "keep-zero"])
def test_rejects_bad_settings(install, env, message):
    install.publish()
    old = install.head()
    result = install.run(**env)
    assert result.returncode == 1
    assert message in result.stderr
    assert install.head() == old
    assert not install.curl_calls()


def test_rejects_extra_arguments(install):
    result = install.run("one", "two")
    assert result.returncode == 1
    assert "usage" in result.stderr.lower()


def test_shows_gits_message_when_git_cannot_use_the_clone(install):
    shutil.move(install.clone / ".git", install.tmp / "moved.git")
    result = install.run()
    assert result.returncode == 1
    assert "not a git repository" in result.stderr  # git's own words


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0, reason="needs root, as Unraid's User Scripts run")
def test_shows_gits_message_about_a_clone_owned_by_someone_else(install):
    for path in [install.clone, *install.clone.rglob("*")]:
        os.chown(path, 12345, 12345, follow_symlinks=False)
    result = install.run()
    assert result.returncode == 1
    assert "dubious ownership" in result.stderr
    assert "safe.directory" in result.stderr


def test_needs_a_github_repo(install):
    install.publish()
    git(install.clone, "remote", "set-url", "origin", "https://user:secret@git.example.invalid/x.git")
    result = install.run()
    assert result.returncode == 1
    assert "UPDATE_GITHUB_REPO" in result.stderr
    assert "secret" not in output(result)  # the remote URL may hold a password


# -- asking GitHub ----------------------------------------------------------------


def test_asks_github_about_the_new_commit(install):
    new = install.publish()
    install.run(str(install.tmp / "backups"))
    (call,) = install.curl_calls()
    assert f"https://api.github.com/repos/thegspiro/dickens-village/commits/{new}/check-runs?per_page=100" in call
    assert "dickens-village-update" in call
    assert "Accept: application/vnd.github+json" in call


@pytest.mark.parametrize("url", ["git@github.com:someone/fork.git", "ssh://git@github.com/someone/fork",
                                 "https://github.com/someone/fork/", "https://x-token:secret@github.com/someone/fork.git"])
def test_reads_the_repo_from_other_github_urls(install, url):
    new = install.publish()
    git(install.clone, "config", f"url.{install.upstream}.insteadOf", url)
    git(install.clone, "remote", "set-url", "origin", url)
    result = install.run(str(install.tmp / "backups"))
    (call,) = install.curl_calls()
    assert f"/repos/someone/fork/commits/{new}/check-runs" in call
    assert "secret" not in output(result) + call


def test_github_repo_can_be_set(install):
    new = install.publish()
    install.run(str(install.tmp / "backups"), UPDATE_GITHUB_REPO="someone/fork")
    (call,) = install.curl_calls()
    assert f"/repos/someone/fork/commits/{new}/check-runs" in call


@pytest.mark.parametrize("runs, message", [
    ([("Python tests", "in_progress", None), *PASSED[1:]], "still running"),
    ([("Python tests", "queued", None)], "still running"),
    ([("Python tests", "completed", "failure"), *PASSED[1:]], "failed"),
    ([("Python tests", "completed", "cancelled")], "failed"),
    ([("Python tests", "completed", "timed_out")], "failed"),
    ([("Python tests", "completed", "failure"), ("Browser tests", "in_progress", None)], "failed"),
    ([], "no checks"),
], ids=["in-progress", "queued", "failure", "cancelled", "timed-out", "failure-and-running", "none"])
def test_waits_until_every_check_passed(install, runs, message):
    install.publish()
    install.set_checks(runs)
    old = install.head()
    result = install.run(str(install.tmp / "backups"))
    assert result.returncode == 0, output(result)
    assert message in result.stdout
    assert "Not updating" in result.stdout
    assert install.head() == old
    assert not deployed(install)
    assert not (install.tmp / "backups").exists()


def test_names_the_checks_it_waits_for(install):
    install.publish()
    install.set_checks([("Python tests", "completed", "failure"), *PASSED[1:]])
    result = install.run()
    assert "Python tests" in result.stdout
    assert "Browser tests" not in result.stdout


def test_more_checks_than_one_page_is_not_a_pass(install):
    install.publish()
    install.checks.write_text(json.dumps({"total_count": 101, "check_runs": [
        {"name": f"check {i}", "status": "completed", "conclusion": "success"} for i in range(100)]}))
    old = install.head()
    result = install.run()
    assert result.returncode == 0, output(result)
    assert "Not updating" in result.stdout
    assert "more than 100 checks" in result.stdout
    assert "((" not in result.stdout
    assert install.head() == old


def test_only_skipped_checks_is_not_a_pass(install):
    install.publish()
    install.set_checks([("Python tests", "completed", "skipped"), ("Docker image builds", "completed", "neutral")])
    old = install.head()
    result = install.run(str(install.tmp / "backups"))
    assert result.returncode == 0, output(result)
    assert "Not updating" in result.stdout
    assert "none of them ran" in result.stdout
    assert install.head() == old
    assert not deployed(install)


@pytest.mark.parametrize("conclusion", ["skipped", "neutral"])
def test_skipped_and_neutral_checks_count_as_passed(install, conclusion):
    install.publish()
    install.set_checks([*PASSED, ("Optional", "completed", conclusion)])
    result = install.run(str(install.tmp / "backups"))
    assert "All 5 checks passed" in result.stdout, output(result)


def test_github_unreachable_changes_nothing(install):
    install.publish()
    old = install.head()
    result = install.run(str(install.tmp / "backups"), FAKE_CURL_FAIL="1")
    assert result.returncode == 1
    assert "Could not ask GitHub" in result.stderr
    assert install.head() == old
    assert not deployed(install)
    assert not (install.tmp / "backups").exists()


@pytest.mark.parametrize("body", ["<html>rate limited</html>", "[]", '{"message": "Not Found"}'],
                         ids=["html", "list", "no-check-runs"])
def test_unreadable_github_answer_changes_nothing(install, body):
    install.publish()
    install.checks.write_text(body)
    old = install.head()
    result = install.run(str(install.tmp / "backups"))
    assert result.returncode == 1
    assert "Could not read GitHub's answer" in result.stderr
    assert install.head() == old
    assert not deployed(install)


# -- one update at a time ---------------------------------------------------------


def lock_dir(install: Install) -> Path:
    return install.clone / ".git" / "dickens-update.lock"


def test_lock_held_by_a_running_update(install):
    install.publish()
    lock = lock_dir(install)
    lock.mkdir()
    (lock / "pid").write_text(f"{os.getpid()}\n")  # this test process is alive
    old = install.head()
    result = install.run()
    assert result.returncode == 1
    assert "Another update" in result.stderr
    assert str(lock) in result.stderr  # how to clear it if that pid is not an update
    assert install.head() == old
    assert lock.exists()  # not ours to remove


def test_stale_lock_being_taken_over_by_another_run_is_left_alone(install):
    finished = subprocess.Popen(["true"])
    finished.wait()
    lock = lock_dir(install)
    lock.mkdir()
    (lock / "pid").write_text(f"{finished.pid}\n")
    takeover = install.clone / ".git" / "dickens-update.lock.takeover"
    takeover.mkdir()
    result = install.run()
    assert result.returncode == 1
    assert "Another update is starting" in result.stderr
    assert str(takeover) in result.stderr
    assert lock.exists() and takeover.exists()


def test_lock_without_a_pid_is_left_alone(install):
    lock = lock_dir(install)
    lock.mkdir()
    result = install.run()
    assert result.returncode == 1
    assert str(lock) in result.stderr
    assert lock.exists()


def test_stale_lock_is_cleared(install):
    finished = subprocess.Popen(["true"])
    finished.wait()
    lock = lock_dir(install)
    lock.mkdir()
    (lock / "pid").write_text(f"{finished.pid}\n")
    result = install.run()
    assert result.returncode == 0, output(result)
    assert "Already up to date" in result.stdout
    assert not lock.exists()
    assert not (install.clone / ".git" / "dickens-update.lock.takeover").exists()


def test_lock_is_released_after_a_failure(install):
    install.publish()
    install.run(FAKE_CURL_FAIL="1")
    assert not lock_dir(install).exists()


# -- backing up, deploying, rolling back ------------------------------------------


def backups(dest: Path) -> list[Path]:
    if not dest.exists():
        return []
    return sorted(p for p in dest.iterdir() if p.name.startswith("dickens-backup-") and not p.name.endswith(".partial"))


def first(calls: list[str], prefix: str) -> int:
    return next(i for i, call in enumerate(calls) if call.startswith(prefix))


def test_updates_when_checks_pass(install):
    old = install.head()
    new = install.publish(message="Count lighted pieces")
    dest = install.tmp / "backups"
    result = install.run(str(dest))
    assert result.returncode == 0, output(result)
    assert install.head() == new
    assert install.running() == new
    assert len(backups(dest)) == 1
    calls = install.compose_calls()
    order = [first(calls, p) for p in ("exec -T db", "exec -T app tar", "build", "up -d")]
    assert order == sorted(order), calls
    assert any("healthz" in call for call in calls[order[-1]:])
    assert f"Updated {old[:7]}" in result.stdout
    assert new[:7] in result.stdout
    assert "Count lighted pieces" in result.stdout
    assert str(backups(dest)[0]) in result.stdout


def test_update_that_changes_update_sh_itself(install):
    script = (install.seed / "scripts" / "update.sh").read_text()
    new = install.publish("scripts/update.sh", script.replace("set -eu", "set -eu\n# a newer updater", 1),
                          "Change the updater")
    result = install.run(str(install.tmp / "backups"))
    assert result.returncode == 0, output(result)
    assert install.head() == new
    assert install.running() == new
    assert "Updated" in result.stdout.splitlines()[-1]


def test_relative_backup_folder_is_from_where_it_was_run(install):
    install.publish()
    result = install.run("my-backups", cwd=install.tmp)
    assert result.returncode == 0, output(result)
    assert len(backups(install.tmp / "my-backups")) == 1
    assert not (install.clone / "my-backups").exists()


def test_default_backup_folder_is_ignored_by_git(install):
    install.publish()
    result = install.run()
    assert result.returncode == 0, output(result)
    assert len(backups(install.clone / "backups")) == 1
    assert git(install.clone, "status", "--porcelain") == ""


def test_keep_is_passed_to_the_backup(install):
    install.publish()
    dest = install.tmp / "backups"
    (dest / "dickens-backup-20200101-000000").mkdir(parents=True)
    result = install.run(str(dest), KEEP="1")
    assert result.returncode == 0, output(result)
    assert [p.name for p in backups(dest)] != ["dickens-backup-20200101-000000"]
    assert len(backups(dest)) == 1


def test_backup_failure_changes_nothing(install):
    old = install.head()
    install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_DB_FAIL="1")
    assert result.returncode == 1
    assert "backup failed" in result.stderr
    assert install.head() == old
    assert install.running() == old
    assert not deployed(install)


def test_untracked_file_in_the_way_changes_nothing(install):
    old = install.head()
    install.publish("notes.txt", "from GitHub\n")
    (install.clone / "notes.txt").write_text("mine\n")
    result = install.run(str(install.tmp / "backups"))
    assert result.returncode == 1
    assert install.head() == old
    assert (install.clone / "notes.txt").read_text() == "mine\n"
    assert not deployed(install)


def test_build_failure_puts_the_code_back(install):
    old = install.head()
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_BUILD_FAIL=new)
    assert result.returncode == 1
    assert "build failed" in result.stderr
    assert install.head() == old
    assert install.running() == old
    assert not any(call.startswith("up") for call in install.compose_calls())


def test_waits_for_the_app_to_come_up(install):
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_HEALTHY_AFTER="1", UPDATE_HEALTH_TIMEOUT="10")
    assert result.returncode == 0, output(result)
    assert install.running() == new
    assert sum("healthz" in call for call in install.compose_calls()) == 2


def test_slow_failing_probes_count_toward_the_timeout(install):
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_UNHEALTHY=new, FAKE_PROBE_DELAY="3",
                         UPDATE_HEALTH_TIMEOUT="2")
    assert result.returncode == 1
    calls = install.compose_calls()
    first_up = first(calls, "up -d")
    rebuild = next(i for i, c in enumerate(calls) if i > first_up and c.startswith("build"))
    probes_of_new = sum("healthz" in c for c in calls[first_up:rebuild])
    assert probes_of_new == 1  # one 3 s probe already used up the 2 s budget


def fake_tool(install: Install, name: str, body: str) -> None:
    """Put a stand-in for `name` first on PATH; it runs the real one for anything it doesn't handle."""
    real = shutil.which(name)
    tool = install.bin / name
    tool.write_text(f"#!/bin/sh\n{body}\nexec {real} \"$@\"\n")
    tool.chmod(0o755)


def hide_uptime(install: Install) -> None:
    # As on a host without Linux's /proc/uptime.
    fake_tool(install, "cat", 'case "$1" in /proc/uptime) exit 1 ;; esac')


def wall_clock_jumps(install: Install, step: int) -> None:
    # date +%s moves `step` seconds on every call, as if the clock were being corrected.
    counter = install.tmp / "date-calls"
    fake_tool(install, "date", f"""case "$1" in
  +%s)
    n=$(( $(cat {counter} 2>/dev/null || echo 0) + 1 ))
    echo "$n" > {counter}
    echo $(( {int(time.time())} + {step} * n ))
    exit 0 ;;
esac""")


def no_wall_clock(install: Install) -> None:
    # A date(1) without +%s, which POSIX doesn't require.
    fake_tool(install, "date", 'case "$1" in +%s) echo "date: invalid format" >&2; exit 1 ;; esac')


def probes_of_new(install: Install) -> int:
    calls = install.compose_calls()
    first_up = first(calls, "up -d")
    rebuild = next((i for i, c in enumerate(calls) if i > first_up and c.startswith("build")), len(calls))
    return sum("healthz" in c for c in calls[first_up:rebuild])


def test_wall_clock_jumping_forward_does_not_cut_the_wait_short(install):
    wall_clock_jumps(install, 3600)
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_HEALTHY_AFTER="1", UPDATE_HEALTH_TIMEOUT="10")
    assert result.returncode == 0, output(result)
    assert install.running() == new
    assert probes_of_new(install) == 2


def test_wall_clock_jumping_back_does_not_stretch_the_wait(install):
    wall_clock_jumps(install, -3600)
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_UNHEALTHY=new, UPDATE_HEALTH_TIMEOUT="2", timeout=30)
    assert result.returncode == 1
    assert "Rolled back to" in result.stderr
    assert probes_of_new(install) == 2  # probe, 2 s pause, probe


def test_without_uptime_slow_probes_count_on_the_wall_clock(install):
    hide_uptime(install)
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_UNHEALTHY=new, FAKE_PROBE_DELAY="3",
                         UPDATE_HEALTH_TIMEOUT="2")
    assert result.returncode == 1
    assert probes_of_new(install) == 1  # one 3 s probe already used up the 2 s budget


def test_without_uptime_a_wall_clock_jumping_back_still_ends_the_wait(install):
    hide_uptime(install)
    wall_clock_jumps(install, -3600)
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_UNHEALTHY=new, UPDATE_HEALTH_TIMEOUT="2", timeout=30)
    assert result.returncode == 1
    assert "Rolled back to" in result.stderr
    assert probes_of_new(install) == 2  # the counted pauses end it


def test_health_wait_without_a_clock_counts_the_pauses(install):
    hide_uptime(install)
    no_wall_clock(install)
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_UNHEALTHY=new, UPDATE_HEALTH_TIMEOUT="2")
    assert result.returncode == 1
    assert "Rolled back to" in result.stderr
    assert probes_of_new(install) == 2  # probe, 2 s pause, probe


@pytest.mark.parametrize("failure", ["FAKE_UNHEALTHY", "FAKE_UP_FAIL"])
def test_new_version_that_does_not_come_up_is_rolled_back(install, failure):
    old = install.head()
    new = install.publish()
    dest = install.tmp / "backups"
    result = install.run(str(dest), UPDATE_HEALTH_TIMEOUT="0", **{failure: new})
    assert result.returncode == 1
    assert install.head() == old
    assert install.running() == old
    text = output(result)
    assert f"Rolled back to {old[:7]}" in text
    assert "not undone" in text
    assert str(backups(dest)[0]) in text
    assert [c.split()[0] for c in install.compose_calls() if c.startswith(("build", "up"))] == ["build", "up", "build", "up"]


def test_rollback_that_does_not_come_up_either(install):
    old = install.head()
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), UPDATE_HEALTH_TIMEOUT="0", FAKE_UNHEALTHY=f"{new} {old}")
    assert result.returncode == 1
    assert install.head() == old
    assert "previous version did not come up either" in result.stderr


def rolled_back_marker(install: Install) -> Path:
    return install.clone / ".git" / "dickens-update.rolled-back"


def unfinished_marker(install: Install) -> Path:
    return install.clone / ".git" / "dickens-update.unfinished"


def test_rolled_back_release_is_not_tried_again(install):
    old = install.head()
    new = install.publish()
    first_night = install.run(str(install.tmp / "backups"), UPDATE_HEALTH_TIMEOUT="0", FAKE_UNHEALTHY=new)
    assert first_night.returncode == 1
    (clean_backup,) = backups(install.tmp / "backups")
    calls_before = len(install.compose_calls())
    # backup.sh names backups by the second; real runs are a night apart.
    result = install.run(str(install.tmp / "next-night"), UPDATE_HEALTH_TIMEOUT="0")
    assert result.returncode == 0, output(result)
    assert "Not updating" in result.stdout
    assert f"{new[:7]} was rolled back" in result.stdout
    assert str(clean_backup) in result.stdout  # still the backup from before that release
    assert str(rolled_back_marker(install)) in result.stdout  # how to try it again
    assert install.head() == old
    assert install.running() == old
    assert not backups(install.tmp / "next-night")
    assert not any(c.startswith(("build", "up")) for c in install.compose_calls()[calls_before:])


def test_rolled_back_release_is_tried_again_once_the_marker_is_removed(install):
    new = install.publish()
    install.run(str(install.tmp / "backups"), UPDATE_HEALTH_TIMEOUT="0", FAKE_UNHEALTHY=new)
    rolled_back_marker(install).unlink()
    result = install.run(str(install.tmp / "next-night"), UPDATE_HEALTH_TIMEOUT="0")
    assert result.returncode == 0, output(result)
    assert install.running() == new


def test_newer_release_after_a_rollback_is_tried(install):
    bad = install.publish()
    install.run(str(install.tmp / "backups"), UPDATE_HEALTH_TIMEOUT="0", FAKE_UNHEALTHY=bad)
    fixed = install.publish("README.md", "third\n", "Fix the release")
    result = install.run(str(install.tmp / "next-night"), UPDATE_HEALTH_TIMEOUT="0")
    assert result.returncode == 0, output(result)
    assert install.head() == fixed
    assert install.running() == fixed
    assert not rolled_back_marker(install).exists()
    assert not unfinished_marker(install).exists()


def test_successful_update_leaves_no_markers(install):
    install.publish()
    result = install.run(str(install.tmp / "backups"))
    assert result.returncode == 0, output(result)
    assert not unfinished_marker(install).exists()
    assert not rolled_back_marker(install).exists()


def test_build_failure_leaves_no_unfinished_marker(install):
    new = install.publish()
    install.run(str(install.tmp / "backups"), FAKE_BUILD_FAIL=new)
    assert not unfinished_marker(install).exists()


# -- interrupted updates ------------------------------------------------------------


@pytest.mark.parametrize("at", ["build", "up -d", "exec -T app python -c"], ids=["build", "up", "health"])
def test_interrupted_update_is_reported_until_checked(install, at):
    old = install.head()
    new = install.publish()
    dest = install.tmp / "backups"
    result = install.run(str(dest), FAKE_KILL_AT=at, UPDATE_HEALTH_TIMEOUT="0")
    assert result.returncode == 1
    assert "Interrupted" in result.stderr
    assert unfinished_marker(install).exists()
    assert not lock_dir(install).exists()

    calls_before = len(install.compose_calls())
    later = install.run(str(install.tmp / "next-night"))
    assert later.returncode == 1
    text = later.stderr
    assert "did not finish" in text
    assert old[:7] in text and new[:7] in text
    assert str(backups(dest)[0]) in text
    assert str(unfinished_marker(install)) in text
    assert "Already up to date" not in later.stdout
    assert not install.curl_calls()[1:]  # GitHub was not asked again
    assert len(install.compose_calls()) == calls_before
    assert not lock_dir(install).exists()


def test_interrupted_before_any_change_is_not_reported(install):
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_KILL_AT="exec -T app python -I")
    assert result.returncode == 1
    assert "Interrupted" in result.stderr
    assert not unfinished_marker(install).exists()
    later = install.run(str(install.tmp / "next-night"))
    assert later.returncode == 0, output(later)
    assert install.running() == new


def test_code_that_could_not_be_put_back_is_reported_next_run(install):
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), FAKE_BUILD_FAIL=new, FAKE_STUCK_INDEX="1")
    assert result.returncode == 1
    assert "Could not put the code back" in result.stderr
    later = install.run(str(install.tmp / "next-night"))
    assert later.returncode == 1
    assert "did not finish" in later.stderr


def test_rollback_that_cannot_rebuild_says_what_is_running(install):
    old = install.head()
    new = install.publish()
    result = install.run(str(install.tmp / "backups"), UPDATE_HEALTH_TIMEOUT="0",
                         FAKE_UNHEALTHY=new, FAKE_BUILD_FAIL=old)
    assert result.returncode == 1
    assert install.head() == old
    assert install.running() == new
    assert f"Could not rebuild {old[:7]}" in result.stderr
    assert f"still running {new[:7]}" in result.stderr
    assert unfinished_marker(install).exists()
