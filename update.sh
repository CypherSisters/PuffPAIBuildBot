#!/usr/bin/env bash
# PuffPAI BuildBot updater (Linux and Mac), D247. The same steps as update.ps1.
# Brings the BuildBot you already have to a newer build, in place: same folder, same bot, same vault and PIN.
#
# The git way, in your git clone (test 16 has no updater, so it comes from the new branch first):
#     git fetch origin test17
#     bash <(git show FETCH_HEAD:update.sh) --branch test17
# Later builds have this file already:  ./update.sh --branch test18
#
# The zip way: unpack the new build anywhere (not inside your BuildBot folder), then in that new folder:
#     ./update.sh ~/BuildBotv2                    (your BuildBot folder; asked when missing)
# From any copy of this file, --from names the new build's folder or .zip.
#
# Undo the last update, in the updated folder:  ./update.sh --back
#
# It asks one question before it changes anything. --dry-run shows every step and changes nothing.
# The steps themselves are in scripts/update_bot.py, run with your BuildBot's own .venv Python. This file only finds
# that Python and, for the git way, fetches the branch from your clone's own origin. Nothing else is downloaded,
# unless the new build needs different Python parts (it says so before it asks).
# ASCII only in what it prints. bash 3.2 is enough: that is what a Mac has.

set -euo pipefail

FOLDER=""
FROM=""
BRANCH=""
BACK=0
DRY_RUN=0
START=0
BOTS=()
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"

say() { printf '%s\n' "$*"; }
fail() { say ""; say "$*"; exit 1; }

usage() {
    cat <<EOF
BuildBot updater for Linux and Mac.

    ./update.sh [FOLDER] [--from ZIP-OR-FOLDER] [--dry-run] [--start]   the zip way
    ./update.sh --branch NAME [--folder FOLDER] [--dry-run]           the git way (FOLDER: here)
    ./update.sh --back [--folder FOLDER]                              undo the last update

  FOLDER     your BuildBot folder, the one with start-buildbot.sh in it (asked when missing)
  --from     the new build: the folder you unpacked it in, or its .zip (default: this file's folder)
  --branch   the git way: the branch on your clone's origin, for example test17
  --bot NAME a bot that uses the folder but has no launcher there (repeat it)
  --back     put back the build and bot files from before the last update
  --dry-run  show every step and change nothing
  --start    start BuildBot when it is done
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --folder)  [ "$#" -ge 2 ] || fail "--folder needs a folder."; FOLDER="$2"; shift ;;
        --from)    [ "$#" -ge 2 ] || fail "--from needs a folder or a .zip."; FROM="$2"; shift ;;
        --branch)  [ "$#" -ge 2 ] || fail "--branch needs a branch name."; BRANCH="$2"; shift ;;
        --bot)     [ "$#" -ge 2 ] || fail "--bot needs a name."; BOTS+=("--bot" "$2"); shift ;;
        --back)    BACK=1 ;;
        --dry-run) DRY_RUN=1 ;;
        --start)   START=1 ;;
        --help|-h) usage; exit 0 ;;
        -*)        usage; fail "'$1' is not something the updater knows. Nothing was changed." ;;
        *)         [ -z "$FOLDER" ] || fail "Give one BuildBot folder. Nothing was changed."; FOLDER="$1" ;;
    esac
    shift
done

if [ -z "$FOLDER" ]; then
    if [ -n "$BRANCH" ]; then
        FOLDER="$(pwd)"
    elif [ "$BACK" = "1" ]; then
        FOLDER="$HERE"
    else
        say ""
        say "BuildBot update"
        say "New build: ${FROM:-$HERE}"
        say "Which BuildBot do you want to update? Drag its folder (the one with start-buildbot.sh in it) into this"
        say "terminal, or type its path, then press Enter."
        printf 'BuildBot folder: '
        read -r FOLDER || FOLDER=""
    fi
fi
# A dragged folder arrives quoted, or with its spaces escaped.
FOLDER="${FOLDER#"${FOLDER%%[![:space:]]*}"}"; FOLDER="${FOLDER%"${FOLDER##*[![:space:]]}"}"
FOLDER="${FOLDER#\'}"; FOLDER="${FOLDER%\'}"; FOLDER="${FOLDER#\"}"; FOLDER="${FOLDER%\"}"; FOLDER="${FOLDER//\\ / }"
case "$FOLDER" in "~"/*) FOLDER="$HOME/${FOLDER#"~/"}" ;; esac
[ -n "$FOLDER" ] || fail "No folder was given, so nothing was changed."
[ -d "$FOLDER" ] || fail "There is no folder at $FOLDER. Nothing was changed."
FOLDER="$(cd "$FOLDER" && pwd)"
PY="$FOLDER/.venv/bin/python"
[ -x "$PY" ] || fail "$FOLDER has no .venv/bin/python, so it is not a BuildBot that install.sh set up. Give the folder with start-buildbot.sh in it. Nothing was changed."

SCRIPT="$HERE/scripts/update_bot.py"
ARGS=(--target "$FOLDER")
TEMP=""
cleanup() { if [ -n "$TEMP" ]; then rm -f "$TEMP"; fi; }
trap cleanup EXIT

if [ -n "$BRANCH" ]; then
    BRANCH_SHAPE='^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$'
    if ! [[ "$BRANCH" =~ $BRANCH_SHAPE ]] || [[ "$BRANCH" == *..* ]]; then fail "'$BRANCH' can't be a branch name. Nothing was changed."; fi
    git -C "$FOLDER" rev-parse --show-toplevel >/dev/null 2>&1 || fail "$FOLDER is not a git clone. For a BuildBot from a zip, use the zip way. Nothing was changed."
    ORIGIN="$(git -C "$FOLDER" remote get-url origin 2>/dev/null || true)"
    [ -n "$ORIGIN" ] || fail "This clone has no origin, so there is nowhere to get the branch from. Nothing was changed."
    ORIGIN="$(printf '%s' "$ORIGIN" | sed -E 's#(://)[^/@[:space:]]*@#\1#')"     # a user name or token is never shown
    if [ "$DRY_RUN" = "1" ]; then
        say "(Practice run: the branch is not fetched. It uses origin/$BRANCH as this clone already has it.)"
    else
        say "Getting branch $BRANCH from origin ($ORIGIN). This is an ordinary git fetch: it downloads the new commit into git's own store and sets origin/$BRANCH, and changes no file in your folder and none of your branches. After this git is only read."
        git -C "$FOLDER" fetch origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" || fail "git fetch did not work. The lines above say why. Nothing was changed."
    fi
    SHA="$(git -C "$FOLDER" rev-parse --verify --quiet "refs/remotes/origin/$BRANCH^{commit}" || true)"
    [ -n "$SHA" ] || fail "origin/$BRANCH is not in this clone. Run without --dry-run, or first: git fetch origin $BRANCH"
    # The steps come from the new build itself: test 16 and older have no updater.
    TEMP="$(mktemp "${TMPDIR:-/tmp}/update_bot.XXXXXX")"
    git -C "$FOLDER" show "$SHA:scripts/update_bot.py" > "$TEMP" 2>/dev/null || fail "Branch $BRANCH has no updater (scripts/update_bot.py). Nothing was changed."
    SCRIPT="$TEMP"
    ARGS+=(--git-branch "$BRANCH" --git-commit "$SHA")
elif [ "$BACK" = "1" ]; then
    ARGS+=(--back)
else
    FROM="${FROM:-$HERE}"
    case "$FROM" in "~"/*) FROM="$HOME/${FROM#"~/"}" ;; esac
    [ -e "$FROM" ] || fail "There is nothing at $FROM. Nothing was changed."
    if [ -d "$FROM" ]; then FROM="$(cd "$FROM" && pwd)"; else FROM="$(cd "$(dirname "$FROM")" && pwd)/$(basename "$FROM")"; fi
    ARGS+=(--source "$FROM")
fi
[ -f "$SCRIPT" ] || fail "The updater's steps are missing ($SCRIPT). Unpack the whole new build and run it again."
if [ "${#BOTS[@]}" -gt 0 ]; then ARGS+=("${BOTS[@]}"); fi
[ "$DRY_RUN" = "1" ] && ARGS+=(--dry-run)
[ "$START" = "1" ] && ARGS+=(--start)

# -I: the Python of the BuildBot being updated, reading nothing from its old code, its folder or PYTHON* settings.
code=0
"$PY" -I -B "$SCRIPT" "${ARGS[@]}" || code=$?
exit "$code"
