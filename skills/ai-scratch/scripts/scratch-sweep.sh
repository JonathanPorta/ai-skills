#!/usr/bin/env bash
#
# scratch-sweep.sh — report or reclaim disk in the designated AI scratch root.
#
#   scratch-sweep.sh                       # dry run: what is reclaimable and why
#   scratch-sweep.sh --dry-run             # same thing, said explicitly
#   scratch-sweep.sh --verbose             # list every kept entry, not a summary
#   scratch-sweep.sh --older-than 14       # only consider entries idle 14+ days
#   scratch-sweep.sh --apply --manifest F  # delete exactly what manifest F approved
#
# A dry run writes a manifest. --apply consumes one and refuses if reality has
# drifted from it, so the thing deleted is the thing that was approved.
#
# Exit codes: 0 done; 1 refused, failed, or an apply that skipped an entry;
# 2 usage; 3 apply refused by a hold; 4 INCOMPLETE dry run: the dependency scan,
# the ownership records or the root listing could not be read in full, so the
# report proves nothing about what is reclaimable. Its last line says so.
#
set -uo pipefail

SELF_DIR="$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd -P)"
# shellcheck source=lib-scratch.sh
. "$SELF_DIR/lib-scratch.sh"

# `git status` is not a read-only operation: it refreshes the index stat cache
# and writes it back, which updates the mtime of .git and .git/index. Those live
# INSIDE the entry being examined, so inspecting a repository marked it as
# modified, and the next run classified it as active work rather than
# reclaimable. One dry run over a real workspace re-dated 1217 of 1551
# repositories and cut the reclaimable set from 816 entries to 99 -- the tool
# disabled itself by looking. This is what GIT_OPTIONAL_LOCKS exists for; it is
# exported once here so it also covers any call site added later.
export GIT_OPTIONAL_LOCKS=0

EXPLICIT_ROOT=""; OLDER_THAN=""; APPLY=0; VERBOSE=0; MANIFEST=""; OUT_MANIFEST=""

while [ $# -gt 0 ]; do
  case "$1" in
    --root)        scratch_need_value $# "--root";        EXPLICIT_ROOT="$2"; shift 2;;
    --root=*)      EXPLICIT_ROOT="${1#*=}"; [ -n "$EXPLICIT_ROOT" ] || scratch_die "--root requires a value" 2; shift;;
    --older-than)  scratch_need_value $# "--older-than";  OLDER_THAN="$2"; shift 2;;
    --older-than=*) OLDER_THAN="${1#*=}"; [ -n "$OLDER_THAN" ] || scratch_die "--older-than requires a value" 2; shift;;
    --manifest)    scratch_need_value $# "--manifest";    MANIFEST="$2"; shift 2;;
    --manifest=*)  MANIFEST="${1#*=}"; [ -n "$MANIFEST" ] || scratch_die "--manifest requires a value" 2; shift;;
    --apply)       APPLY=1; shift;;
    -n|--dry-run)  APPLY=0; shift;;
    -v|--verbose)  VERBOSE=1; shift;;
    -h|--help)     sed -n '3,19p' "$0"; exit 0;;
    *) scratch_die "unknown option: $1" 2;;
  esac
done

[ -z "$OLDER_THAN" ] && OLDER_THAN="$(scratch_config_get AI_SCRATCH_IDLE_DAYS)"
[ -z "$OLDER_THAN" ] && OLDER_THAN=7
case "$OLDER_THAN" in ''|*[!0-9]*) scratch_die "--older-than needs a whole number of days" 2;; esac

scratch_resolve_root "$EXPLICIT_ROOT"
ROOT_REAL="$(scratch_canonical "$SCRATCH_ROOT_RAW")" || exit 1
if reason="$(scratch_root_unsafe_reason "$ROOT_REAL")"; then
  scratch_die "refusing to operate on $ROOT_REAL — that is $reason"
fi
ROOT_ID="$(scratch_devino "$ROOT_REAL")" || scratch_die "cannot identify $ROOT_REAL"

# Extra names the operator wants pinned, beyond the dot-entry convention.
PROTECT_EXTRA="$(scratch_config_get AI_SCRATCH_PROTECT)"

# An operator hold. While it is set, a dry run still reports (so the hold is
# visible and candidates can be reviewed) but --apply refuses outright, before
# any manifest is read. It is a config key, not an environment variable, so it
# binds every session that shares the config, and it is lifted only by an
# explicit `scratch-setup.sh --release`. Name-by-name pins (AI_SCRATCH_PROTECT)
# cannot cover an entry that did not exist when the pin was written; a hold can.
HOLD="$(scratch_config_get AI_SCRATCH_HOLD)"
OWNERS_DIR="$(scratch_owners_dir)"
# Fail fast: an apply under a hold must not even enumerate the root, let alone
# run git in every entry, before refusing.
if [ "$APPLY" = 1 ] && [ -n "$HOLD" ]; then
  scratch_die "apply is on hold: $HOLD — lift it with scratch-setup.sh --release" 3
fi

human() { awk -v k="$1" 'BEGIN{split("KB MB GB TB",u," ");i=1;while(k>=1024&&i<4){k/=1024;i++}printf "%.1f%s",k,u[i]}'; }

# --- classification ---------------------------------------------------------
# Prints the keep reason, or nothing when the entry is reclaimable. Returns 1
# when reclaimable, 0 when kept, and 3 when kept and not released by its owner:
# such an entry is never walked, asked about or measured.
classify() {  # <abs-path> <base-name>
  local path="$1" base="$2" real owner kept=0

  # Ownership first: it is a lookup in the index, and it decides whether the
  # entry is worth any find, git, gh or du. An ownership record (AI_SCRATCH_OWNERS,
  # default ~/devel/worktrees/.owners) that names this entry and says complete
  # AND released is required; nothing else authorizes reclaiming an entry. No
  # record, two records, a record that is not released, or an unreleased record
  # for something inside the entry all keep it: idle, clean and pushed say the
  # entry is probably safe to remove; only its owner can say it is done with
  # (this is the rule that would have kept ai-usage-16 for ai-usage-17's
  # session on 2026-11-03). It is reported below, after the other reasons that
  # cost nothing to establish and say more about the entry.
  real="$(scratch_canonical "$path" 2>/dev/null)" || real="$path"
  owner="$(scratch_owner_keep_reason "$real" "$OWNERS")"
  [ -z "$owner" ] || kept=3

  # Hidden entries at the root are state, not task output. Tools keep queues,
  # caches, locks, and claim files here; task output is named <repo>-<pr>. This
  # is a convention, not a list of tool names, so it covers tools we know
  # nothing about.
  case "$base" in .*) printf 'hidden entry (state by convention)'; return $kept;; esac

  if scratch_protect_matches "$base" "$PROTECT_EXTRA"; then
    printf 'pinned by AI_SCRATCH_PROTECT'; return $kept
  fi

  # Fail closed when the dependency evidence could not be gathered.
  [ "$SCAN_FAILED" = 0 ] || { printf 'dependency scan failed (fail closed)'; return $kept; }
  [ "$OWNERS_FAILED" = 0 ] || { printf 'ownership records unreadable (fail closed)'; return $kept; }

  # Another repository depends on this entry: it lends objects through
  # objects/info/alternates (directly or down a chain), it is the primary of a
  # linked worktree, or the environment names its objects. Deleting it would
  # break that other repository however clean, pushed and idle this one is
  # (this is how ai-usage-16 was removed from under ai-usage-17 on 2026-11-03).
  # Matching is done in awk on whole lines with the path passed through the
  # environment: a grep -F pattern containing a newline would split into two
  # patterns, and the second ("/" or "") matches every line.
  # A dependent that lives inside the entry itself (a submodule, a worktree the
  # entry hosts within itself, a lender/borrower pair in one task directory)
  # goes away with the entry and does not pin it.
  if REAL="$real" awk -F '\t' 'BEGIN{r=ENVIRON["REAL"]}
       { l=$1; d=$2; lin=(l==r || index(l, r "/")==1); din=(d==r || index(d, r "/")==1); if (lin && !din) {f=1; exit} }
       END{exit !f}' "$LENDERS"; then
    printf 'another repository depends on it (lender or worktree primary)'; return $kept
  fi
  # The same check from the host's side, for worktrees the scan did not reach.
  if [ -d "$path/.git/worktrees" ]; then
    local gd
    for gd in "$path"/.git/worktrees/*/gitdir; do
      [ -f "$gd" ] || continue
      case "$(cat "$gd" 2>/dev/null)" in "$path"/*) ;; *) printf 'hosts a linked worktree outside itself'; return $kept;; esac
    done
  fi
  [ -L "$path" ] && { printf 'symlink'; return $kept; }
  [ -d "$path" ] || { printf 'not a directory'; return $kept; }

  # Everything below walks the entry or runs git in it: released entries only.
  # Malformed records are handled above, globally.
  [ -z "$owner" ] || { printf '%s' "$owner"; return 3; }

  # Activity anywhere inside, not just the directory inode. Editing a file in
  # place leaves the parent directory's mtime untouched, so -maxdepth 0 would
  # call an actively edited tree idle.
  #
  # Git's own metadata is not activity. A fetch, a gc, or an index refresh
  # re-dates .git without anyone having done work, and a local commit re-dates
  # it while the thing actually worth protecting -- the commit -- is caught
  # precisely by the unpushed and uncommitted checks below. Counting it meant
  # routine repository housekeeping pinned an entry for a whole idle window:
  # on a real workspace 1364 of 1477 entries had seen no non-git change in
  # seven days while only about 100 were reported reclaimable. .git is matched
  # as a name so this prunes the directory in a clone and the file in a linked
  # worktree alike.
  if scratch_recently_active "$path" "$OLDER_THAN"; then
    printf 'active within %sd' "$OLDER_THAN"; return 0
  fi

  # Every repository inside the candidate, at ANY depth, enumerated NUL-delimited.
  # A newline-delimited list splits a repository living under a newline-bearing
  # path into nonexistent fragments, and a silent `continue` on the resulting
  # failure is indistinguishable from "no repository here".
  #
  # Two shapes are searched. A working tree has .git -- a directory in a clone,
  # a FILE in a linked worktree. A bare repository has neither, so directories
  # holding HEAD + objects + refs count too. Paths inside a .git are skipped:
  # matching .git/HEAD and .git/logs/HEAD would run `git status` where it cannot
  # work and fail every ordinary clone closed.
  local markers="$SCRATCH_WORK/markers.$$"
  : >"$markers"
  find "$path" -name .git -print0 >>"$markers" 2>/dev/null \
    || { printf 'repository discovery failed (fail closed)'; rm -f "$markers"; return 0; }
  find "$path" -type d -name objects -print0 >>"$markers" 2>/dev/null \
    || { printf 'repository discovery failed (fail closed)'; rm -f "$markers"; return 0; }

  local marker repo seen="" out rc
  while IFS= read -r -d '' marker; do
    [ -n "$marker" ] || continue
    case "$marker" in */.git/*) continue;; esac
    repo="$(dirname -- "$marker")"
    case "$marker" in
      */objects) [ -f "$repo/HEAD" ] && [ -d "$repo/refs" ] || continue;;
    esac
    case "$seen" in *"[$repo]"*) continue;; esac
    seen="$seen[$repo]"

    # A marker was found. From here every failure is KEEP, never a skip: an
    # unreadable repository is precisely the case where deletion is unsafe.
    if ! git -C "$repo" rev-parse --git-dir >/dev/null 2>&1; then
      rm -f "$markers"; printf 'git repo present but unreadable (fail closed)'; return 0
    fi

    out="$(git -C "$repo" status --porcelain 2>/dev/null)"; rc=$?
    [ "$rc" -eq 0 ] || { rm -f "$markers"; printf 'git status failed (fail closed)'; return 0; }
    [ -n "$out" ] && { rm -f "$markers"; printf 'uncommitted changes'; return 0; }

    out="$(git -C "$repo" rev-list --count --all HEAD --not --remotes 2>/dev/null)"; rc=$?
    [ "$rc" -eq 0 ] || { rm -f "$markers"; printf 'git rev-list failed (fail closed)'; return 0; }
    case "$out" in ''|*[!0-9]*) rm -f "$markers"; printf 'git rev-list unreadable (fail closed)'; return 0;; esac
    if [ "$out" -gt 0 ] && ! scratch_github_holds_commits "$repo"; then
      rm -f "$markers"; printf 'unpushed commits'; return 0
    fi
  done <"$markers"
  rm -f "$markers"

  printf ''; return 1
}

printf '\n=== disk before ===\n'
df -h "$ROOT_REAL" | sed -n '1p;2p'
printf '\nScratch root: %s  (%s)\n' "$ROOT_REAL" "$SCRATCH_ROOT_SRC"
printf 'Idle threshold: %s days\n' "$OLDER_THAN"
printf 'Ownership records: %s (an entry is reclaimable only with a complete + released record)\n\n' "$OWNERS_DIR"
[ -z "$HOLD" ] || printf 'HOLD ACTIVE: %s\n  --apply will refuse until `scratch-setup.sh --release` lifts it.\n\n' "$HOLD"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/scratch-sweep.XXXXXX")" || exit 1
SCRATCH_WORK="$WORK"
trap 'rm -rf "$WORK"' EXIT
: >"$WORK/candidates"   # hex-name<TAB>devino<TAB>kb
: >"$WORK/keeps"        # reason<TAB>kb, or "-" when the entry was not measured

# Dependency index, built once per run and fail-closed.
#
# A per-entry view cannot see that deleting X breaks Y. Three kinds of
# dependency are indexed as canonical paths of the repository that must stay:
#   1. objects/info/alternates targets (object lenders), relative entries
#      resolved against the borrower's objects directory as git does, symlinks
#      resolved, and chains followed transitively because every repository's
#      alternates file is read, including a lender's own;
#   2. the primary of every linked worktree found (the `gitdir:` pointer in a
#      .git FILE): deleting the primary strands the worktree;
#   3. object directories named by GIT_ALTERNATE_OBJECT_DIRECTORIES in this
#      environment, which git consults exactly like an alternates file.
# Searched at full depth: the root and every directory in AI_SCRATCH_LENDER_SCAN
# (space-separated). Searched to depth 5: the root's parent, so that a sibling
# clone's objects/info/alternates (parent/<repo>/.git/objects/info/alternates)
# is seen. Dependencies declared from anywhere else are not seen: name that
# place in AI_SCRATCH_LENDER_SCAN. A scan that fails, or an alternates file that
# cannot be read, marks the whole run unsafe: every entry is kept and --apply
# refuses, because the absent evidence is exactly what would be needed.
LENDERS="$WORK/lenders"; : >"$LENDERS"
DEPS_ERR="$WORK/deps.err"; : >"$DEPS_ERR"
SCAN_FAILED=0
scan_parent="$(dirname -- "$ROOT_REAL")"
dep_record() {  # <lender-path> <dependent-path> : canonicalize both, append "lender<TAB>dependent"
  local t="${1%/}"; t="${t%/objects}"; t="${t%/.git}"
  local r; r="$(scratch_canonical "$t" 2>/dev/null)" || r="$t"
  local d="${2%/}"; d="${d%/.git}"
  local rd; rd="$(scratch_canonical "$d" 2>/dev/null)" || rd="$d"
  printf '%s\t%s\n' "$r" "$rd" >>"$LENDERS"
}
{
  # shellcheck disable=SC2046
  find "$ROOT_REAL" $(scratch_config_get AI_SCRATCH_LENDER_SCAN) \
       \( -type f -path '*/objects/info/alternates' -o -type f -name .git \) -print0 2>>"$DEPS_ERR"
  find "$scan_parent" -maxdepth 5 \
       \( -type f -path '*/objects/info/alternates' -o -type f -name .git \) -print0 2>>"$DEPS_ERR"
} | while IFS= read -r -d '' f; do
  case "$f" in
    */objects/info/alternates)
      [ -r "$f" ] || { printf 'unreadable: %s\n' "$f" >>"$DEPS_ERR"; continue; }
      objdir="$(dirname -- "$(dirname -- "$f")")"
      borrower="$(dirname -- "$objdir")"   # <repo>/.git or a bare repo
      while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in ''|'#'*) continue;; /*) target="$line";; *) target="$objdir/$line";; esac
        dep_record "$target" "$borrower"
      done <"$f"
      ;;
    */.git)
      [ -r "$f" ] || { printf 'unreadable: %s\n' "$f" >>"$DEPS_ERR"; continue; }
      gd="$(sed -n 's/^gitdir:[[:space:]]*//p' "$f" | head -1)"
      [ -n "$gd" ] || continue
      case "$gd" in /*) ;; *) gd="$(dirname -- "$f")/$gd";; esac
      # <primary>/.git/worktrees/<name> -> <primary>
      wtdir="$(dirname -- "$f")"
      case "$gd" in */.git/worktrees/*) dep_record "${gd%/.git/worktrees/*}" "$wtdir";; *) dep_record "$gd" "$wtdir";; esac
      ;;
  esac
done
if [ -n "${GIT_ALTERNATE_OBJECT_DIRECTORIES:-}" ]; then
  IFS=: read -r -a _envalts <<<"$GIT_ALTERNATE_OBJECT_DIRECTORIES"
  for a in "${_envalts[@]}"; do [ -n "$a" ] && dep_record "$a" "(environment)"; done
fi
LC_ALL=C sort -u -o "$LENDERS" "$LENDERS"
if [ -s "$DEPS_ERR" ]; then
  SCAN_FAILED=1
  printf 'WARNING: dependency scan incomplete; every entry will be kept and --apply refused:\n' >&2
  head -5 "$DEPS_ERR" >&2
fi

# Per-candidate dependency evidence. The whole index also changes whenever any
# session anywhere under the scanned parent adds a worktree, which says nothing
# about the entries approved here, so the manifest binds only what concerns each
# candidate: every index line that names it (as lender or dependent, inside it
# or at it) plus the gitdir pointers of the linked worktrees it hosts.
cand_evidence() {  # <hexname> : prints a sha256 of the evidence for that entry
  local name path real gd ev="$WORK/evidence.$$"
  scratch_hex_decode_exact "$1"; name="$SCRATCH_DECODED"
  path="$ROOT_REAL/$name"
  real="$(scratch_canonical "$path" 2>/dev/null)" || real="$path"
  {
    REAL="$real" awk -F '\t' 'BEGIN{r=ENVIRON["REAL"]}
      { l=$1; d=$2
        if (l==r || index(l, r "/")==1 || d==r || index(d, r "/")==1) print "index\t" $0 }' "$LENDERS"
    for gd in "$path"/.git/worktrees/*/gitdir; do
      [ -f "$gd" ] || continue
      printf 'host\t%s\n' "$(cat "$gd" 2>/dev/null)"
    done
  } | LC_ALL=C sort -u >"$ev"
  scratch_sha256 "$ev"
}

# Ownership index, built once per run from AI_SCRATCH_OWNERS (see
# scratch_owner_record_parse in lib-scratch.sh for the record format). One
# malformed or unreadable record marks the run unsafe exactly like a failed
# dependency scan: the record cannot be attributed to an entry, so no entry
# can be shown to be released.
OWNERS="$WORK/owners"
OWNERS_FAILED=0
if ! scratch_owner_index "$OWNERS_DIR" "$OWNERS"; then
  OWNERS_FAILED=1
  printf 'WARNING: ownership records unreadable or malformed; every entry will be kept and --apply refused:\n' >&2
  scratch_owner_index_malformed "$OWNERS" | head -5 | sed 's/^/  /' >&2
fi

# NUL-delimited enumeration: no filename can split a record. Into a file, so a
# listing that failed is known to be short instead of passing for a small root.
ENUM_FAILED=0
if ! find "$ROOT_REAL" -mindepth 1 -maxdepth 1 -print0 >"$WORK/entries" 2>"$WORK/entries.err"; then
  ENUM_FAILED=1
  printf 'WARNING: the scratch root could not be listed in full:\n' >&2
  head -5 "$WORK/entries.err" >&2
fi
while IFS= read -r -d '' path; do
  base="${path##*/}"
  [ "$base" = "." ] || [ "$base" = ".." ] && continue

  # The parent of a real candidate is the root itself, by identity not string.
  parent_id="$(scratch_devino "$(dirname -- "$path")" 2>/dev/null | cut -d: -f1,2)"
  [ "$parent_id" = "${ROOT_ID%:*}" ] || continue

  reason="$(classify "$path" "$base")"; verdict=$?
  if [ "$verdict" = 3 ]; then kb="-"; size="unmeasured"
  else kb="$(scratch_size_kb "$path")"; kb="${kb:-0}"; size="$(human "$kb")"; fi

  if [ -n "$reason" ]; then
    printf '%s\t%s\n' "$reason" "$kb" >>"$WORK/keeps"
    [ "$VERBOSE" = 1 ] && printf '  KEEP  %-44s %-10s %s\n' "$(scratch_display_name "$base")" "$size" "$reason"
  else
    devino="$(scratch_devino "$path")" || continue
    printf '%s\t%s\t%s\n' "$(scratch_hex_encode "$base")" "$devino" "$kb" >>"$WORK/candidates"
    printf '  FREE  %-44s %s\n' "$(scratch_display_name "$base")" "$size"
  fi
done <"$WORK/entries"

keep_n="$(wc -l <"$WORK/keeps" | tr -d ' ')"
keep_kb="$(awk -F'\t' '{s+=$2} END{print s+0}' "$WORK/keeps")"
keep_unmeasured="$(awk -F'\t' '$2=="-"{n++} END{print n+0}' "$WORK/keeps")"
free_n="$(wc -l <"$WORK/candidates" | tr -d ' ')"
free_kb="$(awk -F'\t' '{s+=$3} END{print s+0}' "$WORK/candidates")"

printf '\n=== kept, by reason ===\n'
awk -F'\t' '{n[$1]++; if ($2=="-") u_n[$1]++; else kb[$1]+=$2} END{for(r in n){k=kb[r];split("KB MB GB TB",u," ");i=1;
  while(k>=1024&&i<4){k/=1024;i++}
  size=sprintf("%.1f%s", k, u[i]); if (u_n[r]==n[r]) size="not measured"; else if (u_n[r]) size=size " + " u_n[r] " not measured"
  printf "  %-32s %5d entries  %s\n", r, n[r], size}}' "$WORK/keeps" | sort -k2 -rn
[ "$VERBOSE" = 1 ] || printf '  (run with --verbose to list every kept entry)\n'

printf '\n=== proposal ===\n'
printf 'keep      %5s entries  %s%s\n' "$keep_n" "$(human "$keep_kb")" \
  "$([ "$keep_unmeasured" = 0 ] || printf ' + %s not measured (not released by an owner)' "$keep_unmeasured")"
printf 'reclaim   %5s entries  %s\n' "$free_n" "$(human "$free_kb")"

if [ "$APPLY" != 1 ]; then
  OUT_MANIFEST="${TMPDIR:-/tmp}/scratch-sweep-manifest.$$"
  { printf '# scratch-sweep manifest v1\n'
    printf 'root\t%s\n' "$(scratch_hex_encode "$ROOT_REAL")"
    printf 'rootid\t%s\n' "$ROOT_ID"
    printf 'idle\t%s\n' "$OLDER_THAN"
    printf 'depscope\tcandidate\n'
    sort "$WORK/candidates" | sed 's/^/candidate\t/'
    while IFS="$(printf '\t')" read -r hexname _; do
      [ -n "$hexname" ] || continue
      printf 'cdeps\t%s\t%s\n' "$hexname" "$(cand_evidence "$hexname")"
    done <"$WORK/candidates" | sort
  } >"$OUT_MANIFEST"
  printf 'sum\t%s\n' "$(scratch_sha256 "$OUT_MANIFEST")" >>"$OUT_MANIFEST"
  printf '\nDry run — nothing was deleted.\n'
  missing=""
  [ "$SCAN_FAILED" = 0 ] || missing="the dependency scan"
  [ "$OWNERS_FAILED" = 0 ] || missing="$missing${missing:+, }the ownership records"
  [ "$ENUM_FAILED" = 0 ] || missing="$missing${missing:+, }the listing of the scratch root"
  if [ -n "$missing" ]; then
    printf '\nINCOMPLETE SCAN — could not read in full: %s. This report does not show what is reclaimable; fix the warnings above and run it again.\n' "$missing"
    exit 4
  fi
  [ "$free_n" -gt 0 ] && printf 'To delete exactly this set:\n  %s --apply --manifest %s\n' "$0" "$OUT_MANIFEST"
  exit 0
fi

# --- apply ------------------------------------------------------------------
[ -n "$MANIFEST" ] || scratch_die "--apply requires --manifest <file> from a dry run" 2
[ -f "$MANIFEST" ] || scratch_die "manifest not found: $MANIFEST"

claimed_sum="$(sed -n 's/^sum\t//p' "$MANIFEST" | tail -1)"
body="$WORK/manifest.body"; grep -v '^sum	' "$MANIFEST" >"$body"
[ "$(scratch_sha256 "$body")" = "$claimed_sum" ] || scratch_die "manifest checksum mismatch — it was modified after the dry run"

# Every record must be structurally exact before it is trusted: hex name, a
# dev:inode, and a size. A malformed line means the manifest is not the artifact
# the dry run produced.
bad="$(scratch_manifest_bad_records "$body")"
[ "${bad:-0}" -eq 0 ] || scratch_die "manifest contains $bad malformed candidate record(s)"

# The removal boundary compares ctimes, so a find that cannot do it must stop the
# run rather than silently fall back to a weaker check. GNU findutils and BSD
# find both support -newerXY; BusyBox does not.
find "$WORK" -maxdepth 0 -newercm "$WORK" >/dev/null 2>&1 \
  || scratch_die "this system's find does not support -newercm, which the removal boundary requires"

[ "$SCAN_FAILED" = 0 ] || scratch_die "dependency scan failed; refusing to apply (see warnings above)"
[ "$OWNERS_FAILED" = 0 ] || scratch_die "ownership records unreadable or malformed; refusing to apply (see warnings above)"
[ "$ENUM_FAILED" = 0 ] || scratch_die "the scratch root could not be listed in full; refusing to apply (see warnings above)"
# Only manifests that record per-candidate dependency evidence are understood;
# an older one (whole-index digest) is refused rather than misread.
grep -q '^depscope	candidate$' "$MANIFEST" \
  || scratch_die "manifest predates per-candidate dependency evidence (or carries none); re-run the dry run with this version"
m_rootid="$(sed -n 's/^rootid\t//p' "$MANIFEST" | tail -1)"
# dev:inode only: the root's ctime moves whenever anything is created or removed
# inside it, which is exactly what a sweep does.
[ "${m_rootid%:*}" = "${ROOT_ID%:*}" ] || scratch_die "manifest was written for a different directory (root identity changed)"

# Set drift: the approved candidates must equal what classification finds now.
sed -n 's/^candidate\t//p' "$MANIFEST" | sort >"$WORK/approved"
# Dependency evidence, candidate by candidate, against the index rebuilt just
# now. Anything else that changed in the index is not this apply's concern.
sed -n 's/^cdeps\t//p' "$MANIFEST" | sort >"$WORK/cdeps"
awk -F'\t' '$1 !~ /^[0-9a-f]+$/ || $2 !~ /^[0-9a-f]{64}$/ || NF != 2 {b++} END{exit b+0}' "$WORK/cdeps" \
  || scratch_die "manifest contains malformed dependency evidence records"
cut -f1 "$WORK/approved" | sort >"$WORK/approved.names"
cut -f1 "$WORK/cdeps" | sort >"$WORK/cdeps.names"
diff -q "$WORK/approved.names" "$WORK/cdeps.names" >/dev/null 2>&1 \
  || scratch_die "manifest dependency evidence does not match its candidates; re-run the dry run"
while IFS="$(printf '\t')" read -r hexname m_ev; do
  [ -n "$hexname" ] || continue
  if [ "$(cand_evidence "$hexname")" != "$m_ev" ]; then
    scratch_hex_decode_exact "$hexname"
    scratch_die "dependency evidence changed since the dry run for candidate '$(scratch_display_name "$SCRATCH_DECODED")' (it started or stopped lending objects, or a worktree was added to it); re-run the dry run and review again"
  fi
done <"$WORK/cdeps"

sort "$WORK/candidates" >"$WORK/current"
if ! diff -q "$WORK/approved" "$WORK/current" >/dev/null 2>&1; then
  printf '\nABORT — the reclaimable set changed since the dry run.\n' >&2
  printf 'Approved %s entries, found %s now. Re-run the dry run and review it again.\n' \
    "$(wc -l <"$WORK/approved" | tr -d ' ')" "$(wc -l <"$WORK/current" | tr -d ' ')" >&2
  exit 1
fi

printf '\n=== deleting ===\n'
# Quarantine, then verify, then delete. Checking identity and immediately calling
# rm -rf leaves a window in which the pathname can be replaced between the check
# and the removal; the replacement is what gets deleted, and apply still reports
# success. Renaming into a staging directory is atomic with respect to the name,
# so whatever was moved is exactly what is then identified and removed -- and if
# the moved object is not the approved one, it is put straight back.
# Exclusive by construction. `mkdir -p` succeeds against a pre-existing
# directory, which meant an unrelated hidden directory could be adopted as
# staging -- and then recursively deleted by the cleanup below along with
# contents nobody approved.
QUAR="$(mktemp -d "$ROOT_REAL/.scratch-sweep-XXXXXX")" || scratch_die "cannot stage removals in $ROOT_REAL"
case "$QUAR" in "$ROOT_REAL"/.scratch-sweep-*) : ;; *) scratch_die "staging directory landed outside the root";; esac
removed=0; skipped=0

while IFS="$(printf '\t')" read -r hexname devino kb; do
  [ -n "$hexname" ] || continue
  scratch_hex_decode_exact "$hexname"; name="$SCRATCH_DECODED"
  shown="$(scratch_display_name "$name")"
  target="$ROOT_REAL/$name"

  now_id="$(scratch_devino "$target" 2>/dev/null)" || { printf '  SKIP  %s (vanished)\n' "$shown"; skipped=$((skipped+1)); continue; }
  [ "$now_id" = "$devino" ] || { printf '  SKIP  %s (replaced since approval)\n' "$shown"; skipped=$((skipped+1)); continue; }
  # dev:inode only: creating the staging directory inside the root updates the
  # ROOT's ctime, so comparing the full triple would reject every candidate.
  [ "$(scratch_devino "$(dirname -- "$target")" | cut -d: -f1,2)" = "${ROOT_ID%:*}" ] || { printf '  SKIP  %s (not a child of the root)\n' "$shown"; skipped=$((skipped+1)); continue; }
  late="$(classify "$target" "$name")"
  [ -z "$late" ] || { printf '  SKIP  %s (%s)\n' "$shown" "$late"; skipped=$((skipped+1)); continue; }

  staged="$QUAR/$hexname"
  # Opens the removal window. Everything from here to the rm is compared against
  # this mark, so any write landing in between is visible regardless of what it
  # touched or whether the writer is still around to be seen.
  touch "$WORK/window" 2>/dev/null || {
    printf '  SKIP  %s (could not mark the removal window)\n' "$shown"
    skipped=$((skipped+1)); continue
  }

  mv -- "$target" "$staged" 2>/dev/null || { printf '  SKIP  %s (could not stage)\n' "$shown"; skipped=$((skipped+1)); continue; }

  # The decisive check, after the object can no longer be swapped under us.
  # Compare dev:inode only here: renaming an object legitimately updates its
  # ctime, so the full triple would mismatch on every successful stage.
  staged_id="$(scratch_devino "$staged" 2>/dev/null)"
  # A second mark, taken after the identity above is recorded. The first mark
  # cannot speak for the staged directory itself because our own rename moved
  # its ctime; this one is placed after that rename, so the directory can be
  # compared against it like anything else.
  #
  # Narrower than the child scan, and honestly so: a change to the entry's own
  # directory is only seen if it lands after this point, whereas a change to
  # anything INSIDE it is seen from before the rename onward. There is no
  # end-to-end test for this line, because a control for it would have to win a
  # race rather than assert a fact -- one written against it passed or failed
  # depending on how long the surrounding code took to run. The child scan below
  # is the load-bearing check; this narrows an edge it cannot reach.
  if ! touch "$WORK/window-root" 2>/dev/null; then
    mv -- "$staged" "$target" 2>/dev/null || printf '  WARN  %s could not be restored; it is in %s\n' "$shown" "$QUAR" >&2
    printf '  SKIP  %s (could not mark the removal window)\n' "$shown"
    skipped=$((skipped+1)); continue
  fi
  if [ "${staged_id%:*}" != "${devino%:*}" ]; then
    mv -- "$staged" "$target" 2>/dev/null || printf '  WARN  %s could not be restored; it is in %s\n' "$shown" "$QUAR" >&2
    printf '  SKIP  %s (identity changed at the deletion boundary)\n' "$shown"; skipped=$((skipped+1)); continue
  fi

  # Capability before activity: ask who can still write BEFORE asking what has
  # been written. Reversing these two leaves a hole -- a writer could append
  # after the activity scan and close before this one, and be missed by both.
  lw=0; scratch_live_writers "$staged" || lw=$?
  if [ "$lw" -ne 0 ]; then
    mv -- "$staged" "$target" 2>/dev/null || printf '  WARN  %s could not be restored; it is in %s\n' "$shown" "$QUAR" >&2
    if [ "$lw" -eq 1 ]; then
      printf '  SKIP  %s (a process still holds it open)\n' "$shown"
    else
      printf '  SKIP  %s (open descriptors cannot be enumerated on this system)\n' "$shown"
    fi
    skipped=$((skipped+1)); continue
  fi

  # Now that no one can still be writing, confirm no one already did.
  if scratch_recently_active "$staged" "$OLDER_THAN"; then
    mv -- "$staged" "$target" 2>/dev/null || printf '  WARN  %s could not be restored; it is in %s\n' "$shown" "$QUAR" >&2
    printf '  SKIP  %s (written to after staging)\n' "$shown"; skipped=$((skipped+1)); continue
  fi

  # The last gate, and the only one that exempts nothing at all.
  #
  # The idle rule above asks how OLD things are, and deliberately ignores the
  # git index, because a stale index timestamp is not evidence of work. That
  # exemption is right for age and wrong for change: a writer that mutated the
  # index after the final classification and then closed left no descriptor to
  # enumerate, no recent file the idle rule would look at, and a valid staged
  # change that apply then deleted.
  #
  # Asking a different question closes it. Not "is anything in here recent"
  # but "did anything in here change since we committed to removing it" --
  # which needs no exemptions, because during this window nothing has any
  # business changing at all, index included.
  # ctime, not mtime. `chmod +x` changes an inode's mode and its ctime while
  # leaving mtime untouched, so an mtime comparison called a permission change
  # no change at all and deleted it. Every inode mutation moves ctime -- content,
  # mode, owner -- so comparing it catches the whole class rather than the one
  # case that prompted this.
  #
  # The staged directory ITSELF is excluded from that scan and checked
  # separately, because our own rename moved its ctime; comparing it to the mark
  # would reject every entry. Its full identity was captured immediately after
  # the rename, so comparing against that instead still catches a change to the
  # directory itself while ignoring the move we performed.
  scratch_change_since "$staged" "$WORK/window" -mindepth 1; c_child=$?
  scratch_change_since "$staged" "$WORK/window-root" -maxdepth 0; c_root=$?
  if [ "$c_child" -ne 0 ] || [ "$c_root" -ne 0 ]; then
    mv -- "$staged" "$target" 2>/dev/null || printf '  WARN  %s could not be restored; it is in %s\n' "$shown" "$QUAR" >&2
    if [ "$c_child" -eq 2 ] || [ "$c_root" -eq 2 ]; then
      printf '  SKIP  %s (could not verify it was unchanged)\n' "$shown"
    else
      printf '  SKIP  %s (changed during the removal transition)\n' "$shown"
    fi
    skipped=$((skipped+1)); continue
  fi

  # Every removal is accounted for. A silent failure here previously left the
  # object to be swept up by a blanket cleanup, reporting "Removed 0 of 1" and
  # exiting 0 while the object was in fact gone.
  # A Go module cache is read-only throughout, and nothing can be unlinked from
  # a read-only directory, so rm -rf alone stops partway. Restore owner write
  # first: the object is staged and has passed every keep rule. chmod -R does
  # not follow symlinks, so nothing outside the staged tree changes.
  chmod -R -- u+w "$staged" 2>/dev/null
  if rm -rf -- "$staged" 2>/dev/null && [ ! -e "$staged" ]; then
    printf '  removed %s\n' "$shown"; removed=$((removed+1))
  else
    printf '  FAIL  %s could not be removed and is staged in %s\n' "$shown" "$QUAR" >&2
    skipped=$((skipped+1))
  fi
done <"$WORK/approved"

# rmdir only: it fails on a non-empty directory rather than destroying whatever
# is inside. Anything left is reported, never silently swept.
if ! rmdir "$QUAR" 2>/dev/null; then
  printf '\nWARNING — staging directory is not empty and was left in place:\n  %s\n' "$QUAR" >&2
  skipped=$((skipped+1))
fi
[ "$skipped" -gt 0 ] && printf '\nINCOMPLETE — %s approved entries were skipped or failed and remain on disk.\n' "$skipped"

printf '\nRemoved %s of %s approved entries.\n' "$removed" "$(wc -l <"$WORK/approved" | tr -d ' ')"
[ "$skipped" -gt 0 ] && EXIT_CODE=1 || EXIT_CODE=0
printf '\n=== disk after ===\n'
df -h "$ROOT_REAL" | sed -n '1p;2p'
exit "${EXIT_CODE:-0}"
