#!/bin/sh
# Wire this repository's skills into Claude Code.
#
#   ./install.sh                        # user-wide only (~/.claude/skills)
#   ./install.sh --project /path/repo   # user-wide + link into one repo
#   CLAUDE_CONFIG_DIR=~/.claude-work ./install.sh   # another config dir
#
# Skills are linked, never copied: after a `git pull` here, every linked
# location has the new version immediately.
#
# Nothing is ever overwritten. A target that already exists as a real file or
# directory is reported and skipped - deal with it by hand and re-run.

set -eu

REPO=$(cd "$(dirname "$0")" && pwd)
SKILLS="$REPO/skills"
PROJECT=""
# The Claude config dir the user-wide links go into. Claude Code reads
# CLAUDE_CONFIG_DIR for a second account or a slim worker dir; pm pins one per
# project and its doctor names it when a skill is missing there.
CFG=${CLAUDE_CONFIG_DIR:-$HOME/.claude}

# Skills that are ALSO linked inside a project repo, each for its own reason:
#
#   simulator-verify    - required. `pm executor doctor` resolves
#                         handoff.runtime_skill only under <repo>/.claude/skills,
#                         so it has to be visible there or the acceptance
#                         contract reports it missing.
#   developing-features - the repo-facing workflow skill. A project-local link
#                         means anyone who opens this repo has it, without having
#                         installed the toolkit user-wide first.
#
# figma-pp stays user-wide: nothing resolves it by project path, and it is only
# relevant in repos that actually have designs to implement.
PROJECT_SCOPED="simulator-verify developing-features"

while [ $# -gt 0 ]; do
  case "$1" in
    --project) PROJECT="${2:?--project needs a path}"; shift 2 ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

# link <source-dir> <target-path>
link() {
  src="$1"; dst="$2"
  if [ -L "$dst" ]; then
    current=$(readlink "$dst")
    if [ "$current" = "$src" ]; then
      echo "  ok       $dst (already linked)"
    else
      echo "  SKIP     $dst - is a link to something else:"
      echo "           $current"
    fi
    return 0
  fi
  if [ -e "$dst" ]; then
    echo "  SKIP     $dst - already exists as a real file/directory."
    echo "           Move or delete it yourself, then re-run. Nothing was touched."
    return 0
  fi
  mkdir -p "$(dirname "$dst")"
  ln -s "$src" "$dst"
  echo "  linked   $dst"
}

echo "skills: $REPO"
echo
echo "user-wide ($CFG/skills):"
for dir in "$SKILLS"/*/; do
  name=$(basename "$dir")
  link "$SKILLS/$name" "$CFG/skills/$name"
done

# A skill that spawns a subagent of its own type ships the definition in its
# agents/ directory; Claude Code only finds it under <config dir>/agents.
# Other files there (another host's agent manifest) are not Claude Code's.
echo
echo "agents ($CFG/agents):"
for f in "$SKILLS"/*/agents/*.md; do
  [ -f "$f" ] || continue
  link "$f" "$CFG/agents/$(basename "$f")"
done

# This repository is public: its own commits go through scripts/check-leaks.sh (client
# names from a denylist kept OUTSIDE the repo, bundle ids, udids, home paths, secrets).
# A hooksPath set on purpose in THIS repo's config is left alone; a global one (e.g. hooks
# switched off everywhere) is overridden for this repository only, and the script says so.
echo
echo "leak check for commits to this repo:"
if git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1; then
  current=$(git -C "$REPO" config --local --get core.hooksPath || true)
  if [ -z "$current" ]; then
    inherited=$(git -C "$REPO" config --get core.hooksPath || true)
    git -C "$REPO" config --local core.hooksPath .githooks
    echo "  set      core.hooksPath = .githooks (pre-commit + commit-msg run scripts/check-leaks.sh)"
    [ -n "$inherited" ] && echo "           (overrides the global '$inherited' for this repository only)"
  elif [ "$current" = ".githooks" ]; then
    echo "  ok       core.hooksPath = .githooks (already set)"
  else
    echo "  SKIP     core.hooksPath is already '$current' - point it at .githooks yourself"
  fi
  deny=${CLAUDE_SKILLS_DENYLIST:-$HOME/.config/claude-skills/denylist.txt}
  [ -f "$deny" ] || echo "  NOTE     no denylist at $deny - only generic patterns are checked"
else
  echo "  SKIP     $REPO is not a git checkout"
fi

if [ -n "$PROJECT" ]; then
  if [ ! -d "$PROJECT" ]; then
    echo >&2
    echo "error: --project path is not a directory: $PROJECT" >&2
    exit 1
  fi
  PROJECT=$(cd "$PROJECT" && pwd)
  echo
  echo "project ($PROJECT):"
  for name in $PROJECT_SCOPED; do
    if [ ! -d "$SKILLS/$name" ]; then
      echo "  SKIP     $name - not in this repository"
      continue
    fi
    link "$SKILLS/$name" "$PROJECT/.claude/skills/$name"
  done

  # Keep the link out of `git status` without editing the shared .gitignore.
  exclude="$PROJECT/.git/info/exclude"
  if [ -d "$PROJECT/.git" ] && ! grep -qxF '.claude/skills/' "$exclude" 2>/dev/null; then
    mkdir -p "$PROJECT/.git/info"
    printf '.claude/skills/\n' >> "$exclude"
    echo "  excluded .claude/skills/ from git status (.git/info/exclude)"
  fi
fi

cat <<'EOF'

Next: each skill reads its own per-repo config directory and will offer to
create it from a template on first run.

  simulator-verify    -> <repo>/.simulator-verify/config.md
  figma-pp            -> <repo>/.figma-pp/config.md
  developing-features -> <repo>/.claude/developing-features/config.md

These directories hold real account data and project specifics. Keep them out
of git.

simulator-verify, first run: skills/simulator-verify/QUICKSTART.md in this repo.
  iOS:     full Xcode selected (xcode-select -p), then once:
           skills/simulator-verify/scripts/wda-sim.sh build
  Android: adb on PATH or in ~/Library/Android/sdk, an emulator or a phone, then
           skills/simulator-verify/scripts/uia2-server.sh ensure
web-verify, once: npm ci in skills/web-verify/
EOF
