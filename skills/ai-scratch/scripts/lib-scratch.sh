# shellcheck shell=bash
# Shared identity and safety rules for the ai-scratch scripts.
#
# Both setup and sweep source this so they cannot disagree about what a root is
# or which roots are safe. Written for bash 3.2 (the macOS system shell): no
# associative arrays, no mapfile, no ${var^^}.

scratch_die() { printf 'scratch: %s\n' "$1" >&2; exit "${2:-1}"; }

# Reject text that cannot survive being stored, displayed, and re-read. A
# newline in a path is the difference between one candidate and two.
scratch_text_is_sane() {  # <text>
  case "$1" in
    '' ) return 1;;
    *[[:cntrl:]]* ) return 1;;
  esac
  return 0
}

# Absolute physical path, symlinks resolved. Empty output means failure, and the
# reason is on stderr. Existence is required: a root we cannot stat is a root we
# cannot reason about.
scratch_canonical() {  # <path>
  local p="$1"
  case "$p" in "~/"*) p="$HOME/${p#\~/}";; esac
  scratch_text_is_sane "$p" || { printf 'scratch: path contains control characters or is empty\n' >&2; return 1; }
  case "$p" in
    /*) : ;;
    *)  printf 'scratch: root must be an absolute path, got: %s\n' "$p" >&2; return 1;;
  esac
  [ -d "$p" ] || { printf 'scratch: not a directory: %s\n' "$p" >&2; return 1; }
  ( CDPATH= cd -P -- "$p" 2>/dev/null && pwd -P ) || {
    printf 'scratch: cannot resolve: %s\n' "$p" >&2; return 1; }
}

# One definition of "unsafe root", used by setup before persisting and by sweep
# before classifying. Prints the reason when unsafe.
scratch_root_unsafe_reason() {  # <canonical-path>
  local r="$1" slashes
  case "$r" in
    /) printf 'the filesystem root'; return 0;;
    "$HOME") printf 'your home directory'; return 0;;
    /tmp|/private/tmp|/var/tmp|/private/var/tmp) printf 'a shared temp directory'; return 0;;
    /Users|/home|/var|/private/var|/usr|/etc|/opt|/Applications|/System|/Library)
      printf 'a shared system directory'; return 0;;
  esac
  # At least two path components, so a single top-level directory can never be
  # a scratch root. Compared on CANONICAL paths, so /tmp/ai-scratch (Linux, two
  # components) and /private/tmp/ai-scratch (macOS, three) both pass.
  slashes="$(printf '%s' "$r" | tr -cd '/' | wc -c | tr -d ' ')"
  [ "$slashes" -ge 2 ] || { printf 'too shallow to be a scratch root'; return 0; }
  return 1
}

# device:inode — object identity that survives a same-path replacement.
scratch_objid() {  # <path>
  ls -di -- "$1" 2>/dev/null | awk '{print $1}' | tr -d ' '
}

# GNU stat is tried FIRST and deliberately. GNU's -f means --file-system and
# takes no format argument, so a BSD-first probe SUCCEEDS on Linux while
# reporting filesystem identity -- identical for every path on one volume, which
# silently defeats the whole point of binding candidates to an inode. BSD stat
# rejects -c outright, so this order is correct on both.
# device:inode:ctime. The inode alone is NOT sufficient: on Linux an rmdir
# followed by mkdir frequently REUSES the inode number, so a replaced directory
# presented an identical dev:ino and was accepted as the approved object. ctime
# changes whenever the inode is re-created or its metadata altered, which closes
# that hole. macOS happened to allocate fresh inodes and hid this entirely --
# Linux CI is what surfaced it. Whole-second ctime was still not enough: a
# reused inode plus a replacement made inside the same second is byte-identical,
# so the ctime is captured at NANOSECOND resolution on both platforms (GNU
# exposes it through %z, BSD through %Fc; %Z and %c are seconds only).
# The ctime field is deliberately kept free of colons: callers split this string
# with `cut -d: -f1,2` and `${id%:*}` to compare dev:inode alone, and a colon in
# the last field would silently shift those boundaries.
scratch_devino() {  # <path>
  local out
  out="$(stat -c '%d %i %Z %z' -- "$1" 2>/dev/null)" && {
    printf '%s' "$out" | awk '{n=index($5,"."); print $1":"$2":"$3"."(n?substr($5,n+1):"0")}'
    return 0
  }
  out="$(stat -f '%d:%i:%Fc' -- "$1" 2>/dev/null)" && { printf '%s' "$out"; return 0; }
  return 1
}

# Once the object has been renamed into quarantine it no longer has a published
# path, so nothing can open it afresh. The set of processes able to write to it
# can therefore only SHRINK, and it is exactly the set already holding a
# descriptor or a working directory inside it from before the rename. That set
# is enumerable, which is what makes this a closure rather than a best-effort
# scan -- a lock is not available to us and is not needed.
#
# This asks who CAN still write. The mtime rescan that follows asks what HAS
# been written. Both are required: a writer that closed its descriptor before
# this scan is invisible here but its writes already landed, so the rescan sees
# them; a writer still holding a descriptor has written nothing yet, so the
# rescan is blind to it but this scan is not.
#
# Not covered, and deliberately so: a writer that mapped the file and then
# closed its descriptor leaves nothing to enumerate, and a process that goes
# looking for the quarantine directory by reading the root can defeat any
# scheme short of a lock. Neither is the in-flight editor or parked shell this
# is meant to protect.
#
# Descriptors belonging to another user's processes are not readable on Linux
# and are not reported. The scratch root is a single-user workspace, so this
# scan is authoritative there.
scratch_live_writers() {  # <dir>; 0 none, 1 writers present, 2 cannot determine
  local dir="$1" link p f
  if [ -d /proc/self/fd ]; then
    for p in /proc/[0-9]*; do
      [ "${p##*/}" = "$$" ] && continue
      for f in "$p"/fd/* "$p"/cwd; do
        link="$(readlink "$f" 2>/dev/null)" || continue
        [ "$link" = "$dir" ] && return 1
        case "$link" in "$dir"/*) return 1;; esac
      done
    done
    return 0
  fi
  if command -v lsof >/dev/null 2>&1; then
    # lsof exits 1 when it simply finds nothing open, so this keys on whether
    # it printed a pid, never on its exit status.
    [ -n "$(lsof -t +D "$dir" 2>/dev/null)" ] && return 1
    return 0
  fi
  return 2
}

# The idle test, defined once. It previously existed in two places -- the
# classifier and the post-stage recheck -- and changing only the classifier left
# apply refusing to remove 767 of the 949 entries it had itself just approved,
# because the two copies disagreed about whether git metadata counted as
# activity. Callers must call this rather than inline a find.
#
# Two specific caches are ignored, NOT the whole of .git. Pruning the entire
# directory was wrong: plenty of what lives under .git is user-authored and
# exists nowhere else, and neither `git status` nor `rev-list --not --remotes`
# can see it. A hand-written .git/hooks/pre-commit is invisible to both. So is a
# commit that has been reset away from every ref and survives only in the
# reflog under .git/logs. Excluding all of .git made each of those look idle and
# deleted it.
#
# What IS ignored is the mtime of the .git entry itself, and the index. The
# entry's own mtime moves for any write anywhere beneath it and so carries no
# information of its own; the index is a cache of the working tree, rebuilt by
# `git reset`, and anything staged in it is reported by the uncommitted check
# instead. Those two are exactly what a status refresh re-dates, which is what
# made 1217 repositories look busy after a single sweep.
#
# The index is matched under any .git so submodules, whose index lives at
# .git/modules/<name>/index, are covered too.
scratch_recently_active() {  # <path> <days>; 0 = active, 1 = idle
  [ -n "$(find "$1" -mtime -"$2" \
            ! -name .git \
            ! \( -name index -path '*/.git/*' \) \
            -print -quit 2>/dev/null)" ]
}

# Did anything under <path> change since <mark>? Returns 0 unchanged, 1 changed,
# 2 COULD NOT TELL -- and the third is the point.
#
# find exits nonzero when its reference file is missing or a subtree cannot be
# read. The previous version discarded both stderr and the exit status and
# tested only stdout, so a comparison that failed to RUN produced no output and
# was read as "nothing changed", which authorized a recursive delete. An I/O or
# permission failure at the last safety gate must never be indistinguishable
# from a clean result: empty output can mean unchanged, but a nonzero exit
# cannot.
scratch_change_since() {  # <path> <mark> [find args...]
  local path="$1" mark="$2"; shift 2
  local out rc
  out="$(find "$path" "$@" -newercm "$mark" -print -quit 2>/dev/null)"; rc=$?
  [ "$rc" -eq 0 ] || return 2
  [ -z "$out" ] || return 1
  return 0
}

# Hex, not base64: encoding flags differ across platforms, hex does not. Used so
# candidate names with newlines, tabs, or globs survive a manifest round trip.
scratch_hex_encode() { printf '%s' "$1" | od -An -v -tx1 | tr -d ' \n'; }
scratch_hex_decode() {
  local h="$1" out=""
  while [ -n "$h" ]; do out="$out\\x${h%"${h#??}"}"; h="${h#??}"; done
  printf '%b' "$out"
}

scratch_sha256() {  # <file>
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | awk '{print $1}'
  elif command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else printf 'nosum'; fi
}

# Names are stored hex-encoded and compared hex-to-hex, so a protected entry
# containing a space or glob is one exact record rather than several word-split
# fragments that match nothing.
scratch_protect_matches() {  # <name> <hex-list>
  local want h
  want="$(scratch_hex_encode "$1")"
  for h in $2; do [ "$h" = "$want" ] && return 0; done
  return 1
}

# Render a filename byte-accurately for review. Every byte is either printed or
# shown as \xNN AT ITS ACTUAL POSITION, so distinct names cannot collide: an
# earlier version escaped only the first line, rendering "a\nbc" and "ab\nc"
# identically. No GNU-only awk features (no strtonum): the hex table is built in
# BEGIN so this behaves the same under BSD and GNU awk.
scratch_display_name() {  # <name>
  printf '%s' "$1" | od -An -v -tx1 | LC_ALL=C awk '
    BEGIN { for (i = 0; i < 16; i++) H[sprintf("%x", i)] = i }
    {
      for (f = 1; f <= NF; f++) {
        v = H[substr($f, 1, 1)] * 16 + H[substr($f, 2, 2)]
        if (v == 92) printf "\\\\"
        else if (v >= 32 && v < 127) printf "%c", v
        else printf "\\x%02x", v
      }
    }'
}

# Decode without losing a trailing newline. Command substitution strips them, so
# a sentinel byte is appended inside the substitution and removed after; without
# this, a name ending in a newline decodes short and apply targets the wrong
# path.
scratch_hex_decode_exact() {  # <hex> -> assigns to SCRATCH_DECODED
  SCRATCH_DECODED="$(scratch_hex_decode "$1"; printf 'X')"
  SCRATCH_DECODED="${SCRATCH_DECODED%X}"
}

# Count structurally invalid candidate records. awk -F'\t' splits on a real tab
# on every platform; `grep -E '\t'` does not -- GNU reads it as a literal "t",
# which rejected every valid manifest on Linux while passing on macOS.
scratch_manifest_bad_records() {  # <file>
  LC_ALL=C awk -F'\t' '
    $1 == "candidate" {
      if (NF != 4 || $2 !~ /^[0-9a-f]+$/ || $3 !~ /^[0-9]+:[0-9]+:[0-9]+(\.[0-9]+)?$/ || $4 !~ /^[0-9]+$/) bad++
    }
    END { print bad + 0 }' "$1"
}

# Size without parsing a pathname. du prints "<size>\t<path>"; a newline inside
# the path spills onto further lines, so only the first line's first field is
# trustworthy.
scratch_size_kb() {  # <path>
  du -sk -- "$1" 2>/dev/null | head -1 | awk '{print $1+0}'
}

scratch_config_path() { printf '%s/config' "${AI_SCRATCH_CONFIG_DIR:-$HOME/.ai-scratch}"; }

scratch_config_get() {  # <KEY>
  local cfg; cfg="$(scratch_config_path)"
  [ -f "$cfg" ] || return 0
  sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$cfg" | tail -1
}

SCRATCH_DEFAULT_ROOT="/tmp/ai-scratch"

# Precedence: explicit argument, environment, config file, built-in default.
# Sets SCRATCH_ROOT_RAW and SCRATCH_ROOT_SRC.
scratch_resolve_root() {  # [explicit]
  if [ -n "${1:-}" ]; then SCRATCH_ROOT_RAW="$1"; SCRATCH_ROOT_SRC="--root"; return 0; fi
  if [ -n "${AI_SCRATCH_ROOT:-}" ]; then SCRATCH_ROOT_RAW="$AI_SCRATCH_ROOT"; SCRATCH_ROOT_SRC="environment"; return 0; fi
  local c; c="$(scratch_config_get AI_SCRATCH_ROOT)"
  if [ -n "$c" ]; then SCRATCH_ROOT_RAW="$c"; SCRATCH_ROOT_SRC="config"; return 0; fi
  SCRATCH_ROOT_RAW="$SCRATCH_DEFAULT_ROOT"; SCRATCH_ROOT_SRC="built-in default"
}

# Guard used by every option that consumes a value, so a missing value is a
# bounded error instead of a `shift 2` that silently fails and loops forever.
scratch_need_value() {  # <count> <flag>
  [ "$1" -ge 2 ] || scratch_die "$2 requires a value" 2
}

# --- ownership records -------------------------------------------------------
# One record per task worktree, as a FLAT JSON object in any layout: one line,
# one key per line, or anything between. Values are strings, true, false, null
# or numbers; no nesting, no arrays, no duplicate keys. The grammar is
# deliberately small so the system awk can validate it without a JSON library
# (jq is not required anywhere in this skill); anything outside it, including
# a missing or trailing comma, is MALFORMED, and a malformed record is a reason
# to keep, never to guess. The sweep consumes three keys:
#   "worktree"  absolute path of the entry the record is about (required)
#   "complete"  true when the task's work is done
#   "released"  true when the owner has said the worktree may be removed
# Everything else (owner_session, purpose, branch, pr, created, last_used, ...)
# is for humans and the wt helper. The helper and the sweep share these
# functions so they cannot disagree about what a record means.
#
# The one parser, as awk functions shared by parse, dump and the index.
# record_read(file) fills R_N, R_KEY[1..R_N], R_TYPE[key] and R_VAL[key]
# (strings still escaped) and returns 1 for a well-formed record, else 0.
# record_status(file) returns released (complete AND released are both true),
# unreleased or malformed, and sets R_WT (empty when malformed). Files are read
# with getline, so any file name is safe and an unreadable or empty file is an
# ordinary "malformed" instead of an aborted run.
# shellcheck disable=SC2016
SCRATCH_RECORD_AWK='
  function record_unescape(s,   out, i, c, n) {
    R_ESC = 1; out = ""; n = length(s)
    for (i = 1; i <= n; i++) {
      c = substr(s, i, 1)
      if (c == "\\") {
        i++; c = substr(s, i, 1)
        if (c != "\\" && c != "\"" && c != "/") { R_ESC = 0; return "" }   # \n, \t, \uXXXX: not guessed at
      }
      out = out c
    }
    return out
  }
  function record_space() { if (match(R_TXT, /^[ \t\r\n]+/)) R_TXT = substr(R_TXT, RLENGTH + 1) }
  function record_read(file,   line, rc, key, typ, val, c) {
    split("", R_KEY); split("", R_TYPE); split("", R_VAL); R_N = 0; R_TXT = ""
    while ((rc = (getline line < file)) > 0) R_TXT = R_TXT line "\n"
    close(file)
    if (rc < 0) return 0
    record_space()
    if (substr(R_TXT, 1, 1) != "{") return 0
    R_TXT = substr(R_TXT, 2)
    while (1) {
      record_space()
      if (!match(R_TXT, /^"[A-Za-z0-9_.-]+"/)) return 0
      key = substr(R_TXT, 2, RLENGTH - 2); R_TXT = substr(R_TXT, RLENGTH + 1)
      record_space()
      if (substr(R_TXT, 1, 1) != ":") return 0
      R_TXT = substr(R_TXT, 2); record_space()
      if (match(R_TXT, /^"([^"\\\001-\037\177]|\\["\\\/bfnrt]|\\u[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f])*"/)) {
        typ = "string"; val = substr(R_TXT, 2, RLENGTH - 2)
      } else if (match(R_TXT, /^(true|false)/)) { typ = "bool"; val = substr(R_TXT, 1, RLENGTH) }
      else if (match(R_TXT, /^null/)) { typ = "null"; val = "" }
      else if (match(R_TXT, /^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?/)) { typ = "number"; val = substr(R_TXT, 1, RLENGTH) }
      else return 0
      R_TXT = substr(R_TXT, RLENGTH + 1)
      if (key in R_TYPE) return 0
      R_KEY[++R_N] = key; R_TYPE[key] = typ; R_VAL[key] = val
      record_space()
      c = substr(R_TXT, 1, 1); R_TXT = substr(R_TXT, 2)
      if (c == "}") break
      if (c != ",") return 0
    }
    record_space()
    return R_TXT == ""
  }
  function record_true(key) { return (key in R_TYPE) && R_TYPE[key] == "bool" && R_VAL[key] == "true" }
  function record_status(file,   wt) {
    R_WT = ""
    if (!record_read(file)) return "malformed"
    if (!("worktree" in R_TYPE) || R_TYPE["worktree"] != "string") return "malformed"
    wt = record_unescape(R_VAL["worktree"])
    if (!R_ESC || substr(wt, 1, 1) != "/") return "malformed"
    if (wt ~ /\/\.\.(\/|$)/ || wt ~ /\/\.(\/|$)/) return "malformed"
    sub(/\/+$/, "", wt); R_WT = (wt == "" ? "/" : wt)
    return (record_true("released") && record_true("complete")) ? "released" : "unreleased"
  }
  # Same output as scratch_hex_encode, without a process per value. LC_ALL=C
  # is required: one character must be one byte.
  function record_hex(s,   i, n, out) {
    if (!R_HEX) { for (i = 1; i < 256; i++) R_BYTE[sprintf("%c", i)] = sprintf("%02x", i); R_HEX = 1 }
    out = ""; n = length(s)
    for (i = 1; i <= n; i++) out = out R_BYTE[substr(s, i, 1)]
    return out
  }
'

# Prints "<status>\t<worktree>" for one record; worktree is empty when malformed.
scratch_owner_record_parse() {  # <file>
  LC_ALL=C awk "$SCRATCH_RECORD_AWK"'
    BEGIN { st = record_status(ARGV[1]); print st "\t" R_WT }' "$1" 2>/dev/null || printf 'malformed\t\n'
}

# The ownership directory: AI_SCRATCH_OWNERS from the config (tilde expanded),
# else ~/devel/worktrees/.owners. One definition for sweep, setup and helpers.
scratch_owners_dir() {
  local d; d="$(scratch_config_get AI_SCRATCH_OWNERS)"
  case "$d" in "~/"*) d="$HOME/${d#\~/}";; "~") d="$HOME";; esac
  printf '%s' "${d:-${HOME:-/nonexistent}/devel/worktrees/.owners}"
}

# Index every record under <owners-dir> into <out> as
# "<status>\t<hex of canonical worktree>\t<hex of record file>", one line per
# record, sorted. Paths are hex-encoded so no byte in a path can ever shift a
# field (a tab or newline in a resolved path would otherwise attribute a record
# to the wrong entry). A directory that does not exist yields an empty index
# (nothing is owned, so nothing is released). Returns 1 when any record is
# malformed, unreadable, not a regular file, or when the directory could not
# be fully enumerated, after writing "malformed" lines naming what failed, so
# the caller can fail closed.
#
# One pass: a fixed number of processes however many records there are. awk
# parses every record, the shell resolves the paths with builtins only, and awk
# encodes the result. The line count is checked at the end, so a stage that
# died part way is an incomplete index, never a shorter one.
scratch_owner_index() {  # <owners-dir> <out-file>
  local dir="$1" out="$2" f tmp n=0 find_rc=0 ok=1 rc=0
  : >"$out"
  [ -n "$dir" ] && [ -d "$dir" ] || return 0
  # Walk the physical directory: find does not descend a symlinked starting
  # point, which would turn a symlinked owners directory into "no records".
  # And never walk a whole home directory for *.json: that is a misconfiguration.
  dir="$(scratch_canonical "$dir")" || { printf 'malformed\t\t%s\n' "$(scratch_hex_encode "$1 (cannot resolve)")" >>"$out"; return 1; }
  local home_real; home_real="$(scratch_canonical "${HOME:-/nonexistent}" 2>/dev/null)" || home_real="${HOME:-/nonexistent}"
  if [ "$dir" = "$home_real" ] || [ "$dir" = / ]; then
    printf 'malformed\t\t%s\n' "$(scratch_hex_encode "$dir (refusing to use a home or root directory for ownership records)")" >>"$out"; return 1
  fi
  if [ ! -r "$dir" ] || [ ! -x "$dir" ]; then
    printf 'malformed\t\t%s\n' "$(scratch_hex_encode "$dir (directory not readable)")" >>"$out"; return 1
  fi
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/scratch-owners.XXXXXX")" || return 1
  find "$dir" -name '*.json' -print0 >"$tmp/found" 2>"$tmp/err" || find_rc=1
  while IFS= read -r -d '' f; do
    # Only a readable regular file is a record. A symlink, a directory named
    # *.json, or an unreadable file cannot be shown to say "released", and
    # cannot be shown NOT to say "unreleased" either: fail closed.
    if [ -L "$f" ] || [ ! -f "$f" ] || [ ! -r "$f" ]; then
      printf 'malformed\t\t%s\n' "$(scratch_hex_encode "$f")" >>"$out"; continue
    fi
    printf '%s\0' "$f" >&3; n=$((n + 1))
  done <"$tmp/found" 3>"$tmp/files"
  if [ "$n" -gt 0 ]; then
    # shellcheck disable=SC2016
    LC_ALL=C xargs -0 awk "$SCRATCH_RECORD_AWK"'
      BEGIN { for (a = 1; a < ARGC; a++) { st = record_status(ARGV[a]); print st "\t" record_hex(ARGV[a]) "\t" R_WT } }
    ' <"$tmp/files" >"$tmp/parsed" 2>/dev/null || ok=0
    # In a subshell, because it changes directory.
    ( while IFS= read -r line; do
        status="${line%%	*}"; line="${line#*	}"; filehex="${line%%	*}"; real="${line#*	}"
        if [ "$status" != malformed ] && scratch_text_is_sane "$real"; then
          # Compare physical paths: a record written through a symlink must still
          # name the entry the sweep sees. A path that does not exist (yet, or any
          # more) is kept verbatim; it matches nothing and releases nothing. A
          # physical path with a control character is refused, like the typed one.
          if [ -d "$real" ] && CDPATH= cd -P -- "$real" 2>/dev/null; then real="$PWD"; fi
          scratch_text_is_sane "$real" || status=malformed
        else status=malformed; fi
        [ "$status" != malformed ] || real=""
        printf '%s\t%s\t%s\n' "$status" "$real" "$filehex"
      done ) <"$tmp/parsed" >"$tmp/resolved" || ok=0
    LC_ALL=C awk -F '\t' -v n="$n" "$SCRATCH_RECORD_AWK"'
      { print $1 "\t" record_hex($2) "\t" $3 }
      END { exit NR != n }' "$tmp/resolved" >>"$out" || ok=0
    [ "$ok" = 1 ] || printf 'malformed\t\t%s\n' "$(scratch_hex_encode "$dir (not every record could be checked)")" >>"$out"
  fi
  # An enumeration error (an unreadable subdirectory) hides records that could
  # make an entry ambiguous or unreleased: the index is incomplete, fail closed.
  if [ -s "$tmp/err" ] || [ "$find_rc" -ne 0 ]; then
    printf 'malformed\t\t%s\n' "$(scratch_hex_encode "$dir (enumeration failed: $(head -1 "$tmp/err"))")" >>"$out"
  fi
  rm -rf "$tmp"
  LC_ALL=C sort -o "$out" "$out" || rc=1
  LC_ALL=C awk -F '\t' '$1 == "malformed" { bad = 1 } END { exit bad }' "$out" || rc=1
  return $rc
}

# Decoded record file names of every malformed index line, one per line.
scratch_owner_index_malformed() {  # <index-file>
  local h
  LC_ALL=C awk -F '\t' '$1 == "malformed" { print $3 }' "$1" | while IFS= read -r h; do
    scratch_display_name "$(scratch_hex_decode "$h")"; printf '\n'
  done
}

# Why <canonical-path> must be kept according to the index, or nothing when
# exactly one well-formed record names it and says complete + released, and no
# unreleased record names anything inside it. Missing, ambiguous and unreleased
# all keep: a record is the only thing that can say "done with this", and its
# absence is not a statement. Matching is hex-to-hex on the index's encoded
# path column; "inside" is a hex prefix followed by the encoded "/" (2f), and
# hex is byte-aligned so a prefix can never split a byte.
scratch_owner_keep_reason() {  # <canonical-path> <index-file>
  local hex out reason filehex
  hex="$(scratch_hex_encode "$1")"
  out="$(R="$hex" LC_ALL=C awk -F '\t' '
    BEGIN { r = ENVIRON["R"]; n = 0; inside = 0 }
    $1 == "malformed" { next }
    $2 == r { n++; st = $1; file = $3 }
    index($2, r "2f") == 1 && $1 != "released" { inside++; ifile = $3 }
    END {
      if (n == 0) { print "no ownership record\t"; exit }
      if (n > 1) { printf "ambiguous ownership (%d records)\t\n", n; exit }
      if (st != "released") { printf "owner record not released\t%s\n", file; exit }
      if (inside > 0) { printf "contains an owned worktree not released\t%s\n", ifile; exit }
    }' "$2")" || { printf 'ownership check failed (fail closed)'; return 0; }
  [ -n "$out" ] || return 0
  reason="${out%%	*}"; filehex="${out#*	}"
  if [ -n "$filehex" ]; then
    printf '%s (%s)' "$reason" "$(scratch_display_name "$(basename "$(scratch_hex_decode "$filehex")")")"
  else
    printf '%s' "$reason"
  fi
}

# Write a record in the flat format above. Strings are escaped for the two
# characters the parser accepts; a value with a control character is refused
# so the file can never be written in a shape the parser calls malformed.
scratch_json_string() {  # <text>
  scratch_text_is_sane "$1" || return 1
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

# Dump a record's fields as "key<TAB>type<TAB>value" (type: string|bool|null|number),
# string values unescaped (empty when they hold an escape we do not decode).
# Prints nothing for a malformed record (callers must check
# scratch_owner_record_parse first). Same parser.
scratch_owner_record_dump() {  # <file>
  LC_ALL=C awk "$SCRATCH_RECORD_AWK"'
    BEGIN {
      if (!record_read(ARGV[1])) exit
      for (i = 1; i <= R_N; i++) {
        k = R_KEY[i]; v = R_VAL[k]; if (R_TYPE[k] == "string") v = record_unescape(v)
        printf "%s\t%s\t%s\n", k, R_TYPE[k], v
      }
    }' "$1" 2>/dev/null
}

# One string field of a record, unescaped; empty when absent or not a string.
scratch_owner_record_get() {  # <file> <key>
  scratch_owner_record_dump "$1" | LC_ALL=C awk -F '\t' -v k="$2" '$1 == k && $2 == "string" { print $3; exit }'
}

# Does GitHub already hold every local commit of this repository? Exit 0 only
# when that is confirmed; every doubt (opt-out, non-GitHub origin, no gh, any
# error, any ref we cannot prove) exits 1, which keeps the entry as "unpushed".
# Typical case: a squash-merged PR branch whose remote branch was deleted. The
# commits are on no remote-tracking ref but GitHub still holds them via the PR.
# Only HEAD and local branch tips are asked about (a held commit implies its
# ancestors are held); reflog commits outside those ancestries are refused. Any other local-only ref (stash, keep refs, tags) is not
# proved here: if it carries commits absent from the remotes, return 1.
scratch_github_holds_commits() {  # <repo>
  local repo="$1" url slug ref sha tips
  [ "${AI_SCRATCH_GITHUB_CHECK:-1}" != "0" ] || return 1
  command -v gh >/dev/null 2>&1 || return 1
  url="$(git -C "$repo" config --get remote.origin.url 2>/dev/null)" || return 1
  case "$url" in
    https://github.com/*) slug="${url#https://github.com/}";;
    ssh://git@github.com/*) slug="${url#ssh://git@github.com/}";;
    git@github.com:*) slug="${url#git@github.com:}";;
    *) return 1;;
  esac
  slug="${slug%/}"; slug="${slug%.git}"
  case "$slug" in */*/*|*/|/*|'') return 1;; esac
  case "$slug" in *[!A-Za-z0-9._/-]*) return 1;; esac

  # Other local-only refs must already be on a remote; we do not prove them.
  local others n
  others="$(git -C "$repo" for-each-ref --format='%(refname)' 2>/dev/null)" || return 1
  while IFS= read -r ref; do
    case "$ref" in ''|refs/heads/*|refs/remotes/*) continue;; esac
    n="$(git -C "$repo" rev-list --count "$ref" --not --remotes 2>/dev/null)" || return 1
    case "$n" in ''|*[!0-9]*) return 1;; esac
    [ "$n" -eq 0 ] || return 1
  done <<EOT
$others
EOT

  tips="$( { git -C "$repo" rev-parse --verify -q 'HEAD^{commit}' 2>/dev/null
             git -C "$repo" for-each-ref --format='%(objectname)' refs/heads 2>/dev/null; } | sort -u)"
  [ -n "$tips" ] || return 1
  local tmo=""
  command -v timeout >/dev/null 2>&1 && tmo="timeout 30"
  while IFS= read -r sha; do
    case "$sha" in ''|*[!0-9a-f]*) return 1;; esac
    # Pinned to github.com, the host the origin check accepted: GH_HOST must not
    # let another host vouch for the commit.
    # shellcheck disable=SC2086
    $tmo gh api --hostname github.com "repos/$slug/commits/$sha" --silent >/dev/null 2>&1 || return 1
  done <<EOT
$tips
EOT
  # Reflog-only history (the commit before an amend or reset) is not an
  # ancestor of any confirmed tip and GitHub may never have seen it. Every
  # reflog commit must be reachable from a confirmed tip or a remote ref.
  # shellcheck disable=SC2086
  n="$(git -C "$repo" rev-list --count --reflog --not --remotes $tips 2>/dev/null)" || return 1
  case "$n" in ''|*[!0-9]*) return 1;; esac
  [ "$n" -eq 0 ] || return 1
  return 0
}
