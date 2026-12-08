#!/bin/sh
# The "What's new" list of a release: the pull requests merged into main since the release before it, one line each,
# newest first, with their links (tools/make-release.sh puts it at the top of the release notes; telegram-announce.sh
# takes it from there when the wiki Home has no "New in" section for the tag).
#   tools/release-changes.sh TAG COMMIT     markdown on stdout; nothing (and 0) when it cannot tell
# The release before TAG is the newest published release (not a draft) other than TAG; its commits up to COMMIT come
# from GitHub's compare API, so a shallow checkout (the Release workflow's) is enough. A merge commit names its pull
# request ("Merge pull request #N from ..."), a squashed one ends in "(#N)"; the line is the pull request's title.
# MU300_CHANGES_PREV names the release before by hand.
set -u
TAG=${1:-}; COMMIT=${2:-}
REPO=${MU300_REPO:-${GITHUB_REPOSITORY:-dikeckaan/mu300-linux}}
[ -n "$TAG" ] && [ -n "$COMMIT" ] || { echo "usage: $0 TAG COMMIT" >&2; exit 2; }
command -v gh >/dev/null 2>&1 || exit 0

prev=${MU300_CHANGES_PREV:-$(gh release list -R "$REPO" --exclude-drafts --limit 30 --json tagName \
    --jq '.[].tagName' 2>/dev/null | grep '^v[0-9]' | grep -vx "$TAG" | head -n1)}
[ -n "$prev" ] || exit 0

nums=$(gh api "repos/$REPO/compare/$prev...$COMMIT" --paginate --jq '.commits[].commit.message | split("\n")[0]' \
        2>/dev/null |
    sed -n -E 's/^Merge pull request #([0-9]+) .*/\1/p; s/.*\(#([0-9]+)\)$/\1/p' | awk '!seen[$0]++')
[ -n "$nums" ] || exit 0

echo "## What's new since $prev"
echo
# newest first: the compare API lists the oldest first
for n in $(printf '%s\n' "$nums" | sed '1!G;h;$!d'); do
    t=$(gh pr view "$n" -R "$REPO" --json title --jq .title 2>/dev/null) || continue
    [ -n "$t" ] || continue
    printf -- '- %s ([#%s](https://github.com/%s/pull/%s))\n' "$t" "$n" "$REPO" "$n"
done
echo
