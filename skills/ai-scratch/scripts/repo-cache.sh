#!/usr/bin/env bash
#
# repo-cache.sh — on-demand repository clones in the AI scratch root.
#
#   repo-cache.sh path    <owner/repo> [--host H]   # print the cached clone, or exit 1
#   repo-cache.sh prepare <owner/repo> [--host H]   # clone on a miss, mark in use, print it
#   repo-cache.sh release <owner/repo> [--host H]   # mark reclaimable, only when safe
#
# As a lookup command (no arguments): PRRQ_FIX_REPO=owner/repo, optionally
# PRRQ_CHECKOUT_HOST (default github.com) and at most one of
# PRRQ_CHECKOUT_PREPARE=1 / PRRQ_CHECKOUT_RELEASE=1.
#
# Each clone is one top-level entry of the scratch root with an ownership record,
# so scratch-sweep.sh reclaims it under its usual rules once released. This
# script never removes a clone and never pushes.
#
# REPO_CACHE_URL_BASE is for tests only: clone from <base>/<host>/<owner>/<repo>.git.
# REPO_CACHE_WAIT_SECONDS bounds the wait for another caller's lock (default 600).
#
# Exit: 0 done, 1 miss (path) or failure, 2 usage or configuration.
#
set -uo pipefail

SELF_DIR="$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=lib-scratch.sh
. "$SELF_DIR/lib-scratch.sh"

# An inherited repository variable would point git somewhere other than the entry.
unset GIT_DIR GIT_WORK_TREE GIT_COMMON_DIR GIT_INDEX_FILE GIT_OBJECT_DIRECTORY \
      GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_NAMESPACE
export GIT_OPTIONAL_LOCKS=0 GIT_TERMINAL_PROMPT=0

die() { printf 'repo-cache: %s\n' "$1" >&2; exit "${2:-1}"; }
usage() { die "usage: repo-cache.sh path|prepare|release <owner/repo> [--host H]" 2; }
g() { git -c core.fsmonitor=false -c gc.auto=0 "$@"; }
lower() { printf '%s' "$1" | LC_ALL=C tr 'A-Z' 'a-z'; }
now() { date +%Y-%m-%dT%H:%M:%S%z; }

part_ok() {  # one host, owner or repository name, safe to put in a path
  case "$1" in ''|.*|-*|*..*|*[!A-Za-z0-9._-]*) return 1;; esac
}

# --- input ------------------------------------------------------------------
ACTION=""; SLUG="${PRRQ_FIX_REPO:-}"; HOST="${PRRQ_CHECKOUT_HOST:-github.com}"
if [ $# -gt 0 ]; then
  case "$1" in path|prepare|release) ACTION="$1";; *) usage;; esac
  [ $# -ge 2 ] || usage
  SLUG="$2"; shift 2
  while [ $# -gt 0 ]; do
    case "$1" in
      --host) scratch_need_value $# "--host"; HOST="$2"; shift 2;;
      *) usage;;
    esac
  done
else
  prep="${PRRQ_CHECKOUT_PREPARE:-}"; rel="${PRRQ_CHECKOUT_RELEASE:-}"
  [ "$prep" != 1 ] || [ "$rel" != 1 ] || die "set at most one of PRRQ_CHECKOUT_PREPARE and PRRQ_CHECKOUT_RELEASE" 2
  ACTION=path
  [ "$prep" != 1 ] || ACTION=prepare
  [ "$rel" != 1 ] || ACTION=release
fi
case "$SLUG" in */*/*) die "repository must be owner/repo" 2;; */*) ;; *) die "repository must be owner/repo" 2;; esac
OWNER="${SLUG%/*}"; REPO="${SLUG#*/}"
part_ok "$HOST" || die "invalid host name" 2
part_ok "$OWNER" || die "invalid owner name" 2
part_ok "$REPO" || die "invalid repository name" 2
# "--" separates the parts of an entry name, and ".git" is a URL suffix.
case "$OWNER" in *--*|*-) die "invalid owner name" 2;; esac
case "$REPO" in *.[Gg][Ii][Tt]) die "give the repository name without .git" 2;; esac
# Host, owner and repository are case-insensitive on the forges, and so is the
# default macOS file system: one spelling per entry.
HOST="$(lower "$HOST")"; OWNER="$(lower "$OWNER")"; REPO="$(lower "$REPO")"

# --- location ---------------------------------------------------------------
# The built-in /tmp default is not a configured root; a cache is never put there.
scratch_resolve_root ""
[ "$SCRATCH_ROOT_SRC" != "built-in default" ] || die "no scratch root is configured (scratch-setup.sh)" 2
ROOT="$(scratch_canonical "$SCRATCH_ROOT_RAW" 2>/dev/null)" || die "the configured scratch root cannot be resolved" 2
if reason="$(scratch_root_unsafe_reason "$ROOT")"; then die "the scratch root is $reason" 2; fi

NAME="prrq-checkout--$HOST--$OWNER--$REPO"
ENTRY="$ROOT/$NAME"
# Task-worktree records live in <owners>/<repo>/, and a repository name there may
# not start with a dot, so this directory cannot collide with them.
RECORD_DIR="$(scratch_owners_dir)/.prrq-checkout-cache"
RECORD="$RECORD_DIR/$NAME.json"
LOCK="$RECORD_DIR/$NAME.lock"
URL_BASE="${REPO_CACHE_URL_BASE:-}"

# --- verification -----------------------------------------------------------
origin_matches() {  # <url>
  local url want
  url="$(lower "${1%/}")"; url="${url%.git}"
  want="$HOST/$OWNER/$REPO"
  case "$url" in
    "https://$want"|"ssh://git@$want"|"ssh://$want"|"git@$HOST:$OWNER/$REPO") return 0;;
  esac
  [ -n "$URL_BASE" ] && [ "$url" = "$(lower "$URL_BASE/$want")" ]
}

# A real directory holding its own full clone of exactly this repository: no
# symlink, linked worktree, borrowed objects or partial clone.
is_our_clone() {  # <dir>
  local d="$1" url
  [ -d "$d" ] && [ ! -L "$d" ] && [ -d "$d/.git" ] && [ ! -L "$d/.git" ] || return 1
  [ ! -e "$d/.git/objects/info/alternates" ] && [ ! -e "$d/.git/commondir" ] || return 1
  g --git-dir="$d/.git" rev-parse --git-dir >/dev/null 2>&1 || return 1
  [ -z "$(g --git-dir="$d/.git" config --get remote.origin.promisor 2>/dev/null)" ] || return 1
  url="$(g --git-dir="$d/.git" config --get-all remote.origin.url 2>/dev/null)" || return 1
  case "$url" in *$'\n'*) return 1;; esac
  origin_matches "$url"
}

# --- record -----------------------------------------------------------------
write_record() {  # <true|false: complete and released>
  local done_flag="$1" tmp created wt purpose
  created=""; [ ! -f "$RECORD" ] || created="$(scratch_owner_record_get "$RECORD" created)"
  wt="$(scratch_json_string "$ENTRY")" || return 1
  purpose="$(scratch_json_string "cached clone of $HOST/$OWNER/$REPO")" || return 1
  created="$(scratch_json_string "${created:-$(now)}")" || return 1
  tmp="$(mktemp "$RECORD.XXXXXX")" || return 1
  { printf '{\n'
    printf '  "repository": "%s",\n' "$OWNER/$REPO"
    printf '  "host": "%s",\n' "$HOST"
    printf '  "worktree": "%s",\n' "$wt"
    printf '  "owner_session": "prrq checkout cache",\n'
    printf '  "purpose": "%s",\n' "$purpose"
    printf '  "created": "%s",\n' "$created"
    printf '  "last_used": "%s",\n' "$(now)"
    printf '  "complete": %s,\n' "$done_flag"
    printf '  "released": %s\n' "$done_flag"
    printf '}\n'
  } >"$tmp" || { rm -f "$tmp"; return 1; }
  # A malformed record freezes every sweep: never land one.
  case "$(scratch_owner_record_parse "$tmp")" in malformed*) rm -f "$tmp"; return 1;; esac
  mv "$tmp" "$RECORD" || { rm -f "$tmp"; return 1; }
}

# --- lock -------------------------------------------------------------------
# mkdir is the lock; the holder's pid is inside. It is stale when that process is
# gone, or when no pid appeared within a minute. Takeover is itself serialized so
# two waiters cannot remove each other's fresh lock.
LOCKED=0; TMP_DIR=""
cleanup() {
  [ -z "$TMP_DIR" ] || rm -rf -- "$TMP_DIR"
  [ "$LOCKED" = 0 ] || { rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null; }
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

older_than_a_minute() { [ -n "$(find "$1" -maxdepth 0 -mmin +1 2>/dev/null)" ]; }
lock_is_stale() {
  local pid; pid="$(cat "$LOCK/pid" 2>/dev/null)"
  case "$pid" in
    ''|*[!0-9]*) older_than_a_minute "$LOCK";;
    *) ! ps -p "$pid" >/dev/null 2>&1;;
  esac
}
take_lock() {
  local wait="${REPO_CACHE_WAIT_SECONDS:-600}" start=$SECONDS
  case "$wait" in ''|*[!0-9]*) die "REPO_CACHE_WAIT_SECONDS must be a number" 2;; esac
  mkdir -p "$RECORD_DIR" 2>/dev/null || die "cannot create the record directory"
  until mkdir "$LOCK" 2>/dev/null; do
    if lock_is_stale && mkdir "$LOCK.takeover" 2>/dev/null; then
      if lock_is_stale; then rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null; fi
      rmdir "$LOCK.takeover"
      continue
    fi
    if [ -d "$LOCK.takeover" ] && older_than_a_minute "$LOCK.takeover"; then rmdir "$LOCK.takeover" 2>/dev/null; fi
    [ $((SECONDS - start)) -lt "$wait" ] || die "timed out waiting for the lock $LOCK"
    sleep 0.2
  done
  LOCKED=1
  printf '%s\n' "$$" >"$LOCK/pid" || die "cannot write the lock"
}

# --- actions ----------------------------------------------------------------
clone_into() {  # <dir>; sets CLONE_ERR
  local url="https://$HOST/$OWNER/$REPO.git"
  [ -z "$URL_BASE" ] || url="$URL_BASE/$HOST/$OWNER/$REPO.git"
  # gh brings its own credentials; plain git is the fallback.
  if [ -z "$URL_BASE" ] && command -v gh >/dev/null 2>&1; then
    gh repo clone "$HOST/$OWNER/$REPO" "$1" >/dev/null 2>&1 && is_our_clone "$1" && return 0
    rm -rf -- "$1"
  fi
  CLONE_ERR="$(git clone --quiet --origin origin -- "$url" "$1" 2>&1 >/dev/null)"
}

do_prepare() {
  take_lock
  if [ ! -e "$ENTRY" ] && [ ! -L "$ENTRY" ]; then
    # A visible sibling: the sweep keeps it (no record) if this process is killed.
    TMP_DIR="$(mktemp -d "$ROOT/$NAME.partial-XXXXXX")" || die "cannot create a temporary directory in the scratch root"
    clone_into "$TMP_DIR" || die "clone failed: $(printf '%s' "${CLONE_ERR:-}" | tr '\n' ' ')"
    is_our_clone "$TMP_DIR" || die "the new clone did not verify as $HOST/$OWNER/$REPO"
    # In use before the clone appears, over any released record of an earlier one.
    write_record false || die "cannot write the ownership record $RECORD"
    [ ! -e "$ENTRY" ] && mv -- "$TMP_DIR" "$ENTRY" || die "cannot move the clone into place at $ENTRY"
    TMP_DIR=""
  else
    is_our_clone "$ENTRY" || die "$ENTRY exists but is not a clone of $HOST/$OWNER/$REPO; left untouched"
    write_record false || die "cannot write the ownership record $RECORD"
  fi
  # Recent activity also keeps a sweep that started before this record write.
  touch "$ENTRY"
  printf '%s\n' "$ENTRY"
}

# Why the clone may not be released, or nothing. Every failed command is a reason.
keep_reason() {
  local out ref tips
  out="$(g -C "$ENTRY" worktree list --porcelain 2>/dev/null)" || { printf 'cannot list worktrees'; return; }
  [ "$(printf '%s\n' "$out" | grep -c '^worktree ')" = 1 ] || { printf 'it has a linked worktree'; return; }
  out="$(g -C "$ENTRY" status --porcelain --untracked-files=all --ignore-submodules=none 2>/dev/null)" || { printf 'git status failed'; return; }
  [ -z "$out" ] || { printf 'it has uncommitted or untracked files'; return; }
  out="$(g -C "$ENTRY" ls-files -v 2>/dev/null)" || { printf 'cannot read the index'; return; }
  # No pipe into grep -q: it stops reading at the first match, the writer of a
  # long listing then fails, and with pipefail a match would read as "none".
  ! LC_ALL=C grep -q '^[a-zS] ' <<<"$out" || { printf 'index flags may hide uncommitted changes'; return; }
  out="$(g -C "$ENTRY" for-each-ref --format='%(refname)' refs/stash refs/heads 2>/dev/null)" || { printf 'cannot list branches'; return; }
  ! grep -qx 'refs/stash' <<<"$out" || { printf 'it has a stash'; return; }
  # HEAD, every local branch, and what their reflogs still remember.
  tips="$(for ref in HEAD $out; do
            g -C "$ENTRY" rev-parse -q --verify "$ref^{commit}" || exit 1
            g -C "$ENTRY" log -g --format=%H "$ref" -- || exit 1
          done 2>/dev/null)" || { printf 'cannot read local commits'; return; }
  # shellcheck disable=SC2086
  out="$(g -C "$ENTRY" rev-list --count $tips --not --remotes 2>/dev/null)" || { printf 'git rev-list failed'; return; }
  [ "$out" = 0 ] || printf 'it has a commit that is on no remote-tracking ref'
}

do_release() {
  [ -e "$ENTRY" ] || return 0
  take_lock
  local why=""
  if ! is_our_clone "$ENTRY"; then why="it is not a clone of $HOST/$OWNER/$REPO"
  else why="$(keep_reason)"; fi
  if [ -n "$why" ]; then printf 'repo-cache: not released: %s: %s\n' "$ENTRY" "$why" >&2; return 0; fi
  write_record true || die "cannot write the ownership record $RECORD"
}

case "$ACTION" in
  path)    is_our_clone "$ENTRY" || exit 1; printf '%s\n' "$ENTRY";;
  prepare) do_prepare;;
  release) do_release;;
esac
