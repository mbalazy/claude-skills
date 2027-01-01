#!/usr/bin/env bash
# test-pre-push.sh - .githooks/pre-push on real pushes from a scratch clone to a scratch bare
# repository. No network; HOME, the denylist and both repositories are in a temp folder.
#
# The values that must be caught are put together here at run time: written out, they would
# stop the commit of this file.
#
# Usage: test-pre-push.sh [-v]     -v prints what the hook said in each case
# Exit:  0 all cases pass, 1 a case failed.

set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERBOSE="${1:-}"
for v in $(git rev-parse --local-env-vars); do unset "$v"; done
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
export HOME="$TMP/home" GIT_CONFIG_NOSYSTEM=1 CLAUDE_SKILLS_DENYLIST="$TMP/denylist"
export GIT_AUTHOR_NAME=alice GIT_AUTHOR_EMAIL=alice@example.com GIT_COMMITTER_NAME=alice GIT_COMMITTER_EMAIL=alice@example.com
mkdir "$HOME"
echo "zorblax" > "$TMP/denylist"

HOME_PATH="/Use""rs/zenobia/notes"
MAIL="zenobia""@zorb.io"
# a shape check-leaks.sh does not know and gitleaks does
SECRET="$(printf '%s' zenobia | shasum | cut -c1-40)"
ZERO=0000000000000000000000000000000000000000
FAILED=0; N=0

# fresh - a remote that holds one commit with the repo's hooks, and a clone of it
fresh() {
  N=$((N + 1)); REMOTE="$TMP/$N.git"; WORK="$TMP/$N"
  git init -q --bare -b main "$REMOTE"; git init -q -b main "$WORK"
  cd "$WORK" || exit 1
  git remote add origin "$REMOTE"
  mkdir scripts; cp -R "$ROOT/.githooks" .; cp "$ROOT/scripts/check-leaks.sh" scripts/
  printf '# fictional\n' > .leak-allow
  commit base
  git push -q origin main
  git config core.hooksPath .githooks
}
# commit <message> - everything in the tree, past the two commit hooks: what they missed is what is tested
commit() { git add -A; git -c core.hooksPath=/dev/null commit -q --allow-empty -m "$1"; }
add() { printf '%s\n' "$2" >> "$1"; commit "${3:-change $1}"; }

# pushes / refused <case> <text the hook must say> <git push arguments>
pushes() { try 0 "$@"; }
refused() { try 1 "$@"; }
try() {
  local want="$1" name="$2" say="$3" before after rc=0; shift 3
  before="$(git -C "$REMOTE" for-each-ref)"
  OUT="$(git push "$@" 2>&1)" || rc=1
  after="$(git -C "$REMOTE" for-each-ref)"
  if [ "$rc" = "$want" ] && [[ "$OUT" == *"$say"* ]] && { [ "$want" = 0 ] || [ "$before" = "$after" ]; }; then
    echo "ok    $name"; [ -z "$VERBOSE" ] || printf '%s\n' "$OUT" | sed 's/^/        /'
  else
    echo "FAIL  $name (exit $rc, wanted $want, saying: $say)"; printf '%s\n' "$OUT" | sed 's/^/        /'; FAILED=1
  fi
}

fresh
add a.txt "a clean line"
add b.py "@contextlib.contextmanager"
add c.txt "++ b/x is a line, not a header"
pushes "a clean range, with a decorator" "3 new commit(s) audited, clean" origin main

fresh; add a.txt "see $HOME_PATH"
refused "a home directory in an added line" "$(git rev-parse --short HEAD) a.txt:1: home-path: " origin main

fresh; printf 'one\ntwo\n' > a.txt; commit two; add a.txt "see $HOME_PATH"; SHA="$(git rev-parse --short HEAD)"
printf 'one\ntwo\n' > a.txt; commit "remove it"; add a.txt "later"
refused "added in one commit, removed in the next" "$SHA a.txt:3: home-path: " origin main
[[ "$OUT" == *"The range: git log -p"* ]] || { echo "FAIL  the range is not named"; FAILED=1; }

fresh; add a.txt fine "a title

seen in $HOME_PATH"
refused "a home directory in a message" "message:3: home-path: " origin main
fresh; add a.txt fine "the zorblax job"
refused "a denylist name in a message" "message:1: denylist: zorblax" origin main

fresh; git switch -q -c side; add a.txt side; git switch -q main; add a.txt main
git merge -q side >/dev/null 2>&1; printf 'see %s\n' "$MAIL" > a.txt; commit "merge side"
refused "what only the merge commit adds" "a.txt:1: email: $MAIL" origin main

fresh; add "a b ż.txt" "see $MAIL"
refused "a file name with a space" "a b ż.txt:1: email: $MAIL" origin main

fresh; printf '%s\n' "$MAIL" >> .leak-allow; commit allow; add a.txt "see $MAIL"
pushes "a value listed in .leak-allow" "2 new commit(s) audited, clean" origin main

# What the remote already has is not looked at again, whichever branch of it holds it.
fresh; add a.txt "see $HOME_PATH"; git -c core.hooksPath=/dev/null push -q origin main
git switch -q -c topic; add b.txt clean
pushes "a new branch: only its own commits" "1 new commit(s) audited, clean" origin topic
add b.txt "see $MAIL"; git switch -q -c topic2
refused "a new branch with a hit" "b.txt:2: email: $MAIL" origin topic2
git switch -q main; git branch same
pushes "a new branch with no commit of its own" "no new commits to audit" origin same
git switch -q topic
refused "two refs, one with a hit" "b.txt:2: email: $MAIL" origin main topic2
pushes "a deleted ref" "[deleted]" origin :same
if [[ "$OUT" == *pre-push* ]]; then echo "FAIL  a deletion was audited"; FAILED=1; fi

# The remote moved on and this clone has not fetched it.
fresh; git clone -q "$REMOTE" "$TMP/other"; (cd "$TMP/other" && add o.txt other && git push -q origin main)
add a.txt "see $MAIL"
refused "a remote sha this clone does not have" "a.txt:1: email: $MAIL" -f origin main

fresh; git worktree add -q -b lane "$TMP/lane"; cd "$TMP/lane" || exit 1; add a.txt "see $HOME_PATH"
refused "from a worktree" "a.txt:1: home-path: " origin lane
git reset -q --hard main; add a.txt clean
pushes "from a worktree, clean" "1 new commit(s) audited, clean" origin lane

fresh; add a.txt clean; rm scripts/check-leaks.sh
refused "no check-leaks.sh in the tree" "nothing was pushed" origin main
fresh
if echo "refs/heads/main 1111111111111111111111111111111111111111 refs/heads/main $ZERO" | .githooks/pre-push origin x 2>/dev/null; then
  echo "FAIL  a commit that cannot be read passed"; FAILED=1; else echo "ok    a commit that cannot be read"; fi

if command -v gitleaks >/dev/null 2>&1; then
  fresh; add a.txt "api_key = \"$SECRET\""; SHA="$(git rev-parse HEAD)"; rm a.txt; commit "remove it"
  refused "a secret only gitleaks knows, removed later" "$SHA" origin main
else
  echo "skip  gitleaks is not installed"
fi
# gitleaks says 0 when it could not read the range
fresh; add a.txt clean; mkdir "$TMP/bin"
printf '#!/bin/sh\necho "10:00PM ERR [git] fatal: bad revision"\nexit 0\n' > "$TMP/bin/gitleaks"; chmod +x "$TMP/bin/gitleaks"
PATH="$TMP/bin:$PATH" refused "gitleaks read nothing" "could not read the range" origin main
fresh; add a.txt clean
PATH=/usr/bin:/bin pushes "without gitleaks" "1 new commit(s) audited, clean" origin main

[ "$FAILED" = 0 ] && echo "all cases pass"
exit "$FAILED"
