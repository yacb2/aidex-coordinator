#!/usr/bin/env bash
# test-public-denylist.sh: no private term reaches this public repo by its files, their names or its commit messages.
# The terms are in a private list read at run time (one POSIX ERE per line, any case, '#' and blank lines ignored). This file
# holds none, and its own checks use invented words.
#
#   test-public-denylist.sh                    checks of the check itself, then the tree and the index
#   test-public-denylist.sh --tree             the tree and the index of the current repo only (pre-commit)
#   test-public-denylist.sh --commits <revs>   messages, added lines and file names of commits (git log arguments)
#   test-public-denylist.sh --stdin            text
#
# List: $COORDINATOR_PUBLIC_DENYLIST, else .claude/public-denylist-aidex-coordinator.txt beside the main checkout. Without a list
# the default mode prints SKIP and exits 2; the other modes fail, so that a commit or push is refused.
# No \b in a term: git grep -E matches nothing with it on macOS; write (^|[^A-Za-z0-9]).
set -uo pipefail
SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)/test-public-denylist.sh"
ROOT="$(dirname "$(dirname "$SELF")")"
common="$(env -u GIT_DIR git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"
LIST="${COORDINATOR_PUBLIC_DENYLIST:-${common:+$(dirname "$common")/../.claude/public-denylist-aidex-coordinator.txt}}"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/denylist.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

die() { echo "public-denylist: $*" >&2; exit 1; }
need_list() {
  [[ -f "$LIST" ]] || die "no list at ${LIST:-<unresolved>}"
  tr -d '\r' < "$LIST" | sed -E 's/[[:space:]]+$//' | grep -vE '^[[:space:]]*(#|$)' > "$TMP/p"
  [[ -s "$TMP/p" ]] || die "$LIST has no entries"
}
# clean <where> <command...>: the command is a search; only its exit 1 (no match) is clean, so an unreadable list fails too
clean() {
  local where="$1" rc; shift
  "$@" >&2; rc=$?
  [[ $rc -eq 1 ]] || die "listed term in $where, or the list cannot be read (exit $rc)"
}
# twice <search...>: in UTF-8, for accents in any case, and byte by byte, because an invalid byte hides the rest of its line
twice() {
  local rc a; LC_ALL=en_US.UTF-8 "$@"; a=$?
  LC_ALL=C "$@"; rc=$?
  [[ $a -eq 1 ]] && return $rc
  return $a
}
text() { cat > "$TMP/text"; twice grep -inaE -f "$TMP/p" "$TMP/text"; }
names() { git -c core.quotePath=false ls-files -co --exclude-standard | text; }
links() { git ls-files -s | awk '$1 == 120000 { print $2 }' | while read -r blob; do git cat-file -p "$blob"; echo; done | text; }
messages() { git log --format=%B "$@" > "$TMP/log" || die "git log $* failed"; text < "$TMP/log"; }
added() {
  git -c core.quotePath=false log -p -m --text --no-color --no-ext-diff --no-textconv --no-renames -U0 --diff-filter=d --format= "$@" > "$TMP/log" || die "git log $* failed"
  grep -av '^-' "$TMP/log" | text
}

case "${1:-}" in
  --stdin) need_list; clean "the text" text; exit 0 ;;
  --commits) shift; need_list; clean "a commit message" messages "$@"; clean "a commit" added "$@"; exit 0 ;;
  --tree)
    need_list
    cd "$(git rev-parse --show-toplevel)" || die "not in a repo"
    clean "a file" twice git grep --untracked -inaE -f "$TMP/p"
    clean "the index" twice git grep --cached -inaE -f "$TMP/p"
    clean "a file name" names
    clean "the target of a link" links
    exit 0 ;;
  "") ;;
  *) echo "usage: $0 [--tree|--commits <revs>|--stdin]" >&2; exit 64 ;;
esac

FAIL=0
check() { # check <ok|refused> <label> <command...>
  local want="$1" label="$2" got=ok; shift 2
  "$@" >/dev/null 2>&1 || got=refused
  [[ $got == "$want" ]] || { echo "FAIL: $label: $got, expected $want"; FAIL=1; }
}
stdin() { printf '%s\n' "$1" | bash "$SELF" --stdin; }
printf '# comment #|.\n\nzorblax  \r\n(^|[^A-Za-z0-9])QQX-[0-9]\nqu(é|e)x\n' > "$TMP/list"
export COORDINATOR_PUBLIC_DENYLIST="$TMP/list"
for t in "Zorblax here" "ZORBLAX" "see QQX-12" "QQX-1 at start" "Quéx" "QUÉX"; do check refused "text '$t'" stdin "$t"; done
for t in "zorbla x" "AQQX-1" "QQX-a" "# comment" ""; do check ok "text '$t'" stdin "$t"; done

# git exports GIT_DIR and others to what a hook or `rebase -x` runs: with them set, the lines below would write to that repo
unset $(git rev-parse --local-env-vars)
git init -q -b main "$TMP/repo" && cd "$TMP/repo" || exit 1
git config user.email t@t && git config user.name t && git config core.hooksPath "$ROOT/.githooks"
echo clean > a && git add a
check ok "clean commit" git commit -qm "init"
BASE="$(git rev-parse HEAD)"
echo zorblax > new
check refused "term in an untracked file" bash "$SELF" --tree
git add new && echo clean > new
check refused "commit with a term staged and gone from the file" git commit -qm "feat: x"
git rm -qf --cached new; rm new
echo clean > zorblax.md
check refused "term in a file name" bash "$SELF" --tree
rm zorblax.md
mkdir sub && echo zorblax > top.txt
check refused "term above the current folder" bash -c 'cd sub && bash "$1" --tree' _ "$SELF"
rm top.txt
echo clean > quéx.md
check refused "term in a file name that is not ASCII" bash "$SELF" --tree
rm quéx.md
printf 'caf\351 QQX-5\n' > latin
check refused "term after a byte that is not UTF-8, file" bash "$SELF" --tree
rm latin
check refused "term after a byte that is not UTF-8, text" stdin "$(printf 'caf\351 QQX-5')"
ln -s /home/zorblax link && git add link
check refused "commit of a link to a path with a term" git commit -qm "feat: link"
git rm -qf --cached link; rm link
echo b > b && git add b
check refused "commit message with a term" git commit -qm "feat: fixes QQX-7"
check refused "commit message with a term in a line that starts with #" git commit -qm "feat: x" -m "# zorblax"
git checkout -q -b QQX-8-branch
check ok "commit through the editor on a branch with a term" env GIT_EDITOR='f() { echo "feat: b" | cat - "$1" > "$1.n" && mv "$1.n" "$1"; }; f' git commit -q
echo b3 > b && git add b
check refused "commit through the editor with a term after a byte that is not UTF-8" \
  env GIT_EDITOR='f() { printf "caf\\351\n\nQQX-7\n" > "$1"; }; f' git commit -q
git reset -q --hard && git checkout -q main && git merge -q --ff-only QQX-8-branch && git branch -qd QQX-8-branch \
  || { echo "FAIL: back to main"; exit 1; }
echo b2 > b && git add b
git -c core.hooksPath=/dev/null commit -qm "feat: fixes QQX-7"
HIT="$(git rev-parse HEAD)"
echo c > c && git add c && git commit -qm "feat: clean"
TIP="$(git rev-parse HEAD)"
Z=0000000000000000000000000000000000000000
push() { printf 'refs/heads/QQX-9-local %s %s %s\n' "$1" "${3:-refs/heads/x}" "$2" | bash "$ROOT/.githooks/pre-push" origin url; }
check ok "push of clean commits" push "$TIP" "$HIT"
check refused "push with a term in a message" push "$TIP" "$BASE"
check refused "first push with a term" push "$TIP" "$Z"
check refused "push over a remote commit not fetched" push "$TIP" 1111111111111111111111111111111111111111
check ok "deleting a remote branch" push "$Z" "$TIP"
check refused "push of a ref with a term" push "$TIP" "$HIT" refs/heads/QQX-9
git update-ref refs/remotes/other/x "$HIT"
check refused "first push of what only another remote has" push "$TIP" "$Z"
git update-ref -d refs/remotes/other/x
git tag -a v1 -m "zorblax release"
check refused "push of a tag with a term in its message" push "$(git rev-parse v1)" "$TIP" refs/tags/v1
git -c user.name=zorblax tag -a v2 -m "second release"
check ok "push of a clean tag by an author with a listed name" push "$(git rev-parse v2)" "$TIP" refs/tags/v2
echo zorblax > gone && git add gone && git -c core.hooksPath=/dev/null commit -qm "feat: add"
git rm -q gone && git commit -qm "feat: remove"
check refused "push of a term that a later commit removes" push "$(git rev-parse HEAD)" "$TIP"
check ok "push that only removes a term already there" push "$(git rev-parse HEAD)" "$(git rev-parse HEAD~1)"
printf 'one\nzorblax\nthree\n' > near.txt && git add near.txt && git -c core.hooksPath=/dev/null commit -qm "feat: near"
printf 'one\nthree\nfour\n' > near.txt && git add near.txt && git commit -qm "feat: near, clean"
check ok "push that removes a line with a term from a file" push "$(git rev-parse HEAD)" "$(git rev-parse HEAD~1)"
echo '*.cfg diff=hide' > .gitattributes && git config diff.hide.textconv true && echo zorblax > a.cfg && git add . && git -c core.hooksPath=/dev/null commit -qm "feat: cfg"
check refused "push of a term that a textconv filter hides" push "$(git rev-parse HEAD)" "$(git rev-parse HEAD~1)"
git -c core.hooksPath=/dev/null reset -q --hard HEAD~1
for bad in absent malformed empty; do
  case $bad in malformed) printf 'zorblax\nfoo(bar\n' > "$TMP/$bad" ;; empty) printf '# only\n\n' > "$TMP/$bad" ;; esac
  export COORDINATOR_PUBLIC_DENYLIST="$TMP/$bad"
  check refused "$bad list, text" stdin "generic"
  check refused "$bad list, tree" bash "$SELF" --tree
  check refused "$bad list, push" push "$TIP" "$HIT"
done
unset COORDINATOR_PUBLIC_DENYLIST
# two public repos can share a workspace: only the list with this repo's name counts
mkdir -p "$TMP/ws/.claude" "$TMP/ws/repo/tests" && cp "$SELF" "$TMP/ws/repo/tests/" && git init -q "$TMP/ws/repo"
own() { printf '%s\n' "$1" | bash "$TMP/ws/repo/tests/test-public-denylist.sh" --stdin; }
echo quuxle > "$TMP/ws/.claude/public-denylist.txt"
check refused "only the list of another repo, clean text" own "generic"
echo zorblax > "$TMP/ws/.claude/public-denylist-aidex-coordinator.txt"
check refused "own list, own term" own "zorblax"
check ok "own list, term of another repo" own "quuxle"
[[ $FAIL -eq 0 ]] || exit 1

cd "$ROOT" || exit 1
[[ -f "$LIST" ]] || { echo "SKIP: no private list"; exit 2; }
bash "$SELF" --tree || exit 1
echo "OK: tree and index clean"
