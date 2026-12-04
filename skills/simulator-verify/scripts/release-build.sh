#!/usr/bin/env bash
# release-build.sh - build a React Native RELEASE app (JS embedded as main.jsbundle, no
# Metro) from the tree under test, install it on a physical iPhone, and record which tree
# content and which install it was, so that rig-check.sh can prove later which code the
# phone runs. Mechanism: lib/native.sh (the tree fingerprint and the record file).
#
# Why: rig-check.sh proves a Debug app through a Metro marker, and a Release build has no
# Metro. On 2026-12-01 and 12-03 which code ran on the phone was shown only by build order
# ("built from a clean tree at commit X, then installed") and one `strings | grep`, and a
# report had to call the phone runs "unverified which code ran".
#
# Proof without reading the phone's files (devicectl cannot copy an app bundle off it):
#   - the tree fingerprint before and after the build must match (lib/native.sh);
#   - every install gets a NEW bundle container on the phone - measured 2026-12-04, three
#     installs of the same .app on an iPhone 12 (iOS 27) gave three different
#     /private/var/containers/Bundle/Application/<UUID>/ paths - so the path read right
#     after OUR install identifies it: while `devicectl device info apps` still names that
#     path, nothing has been installed over it.
#
# Usage:
#   release-build.sh [options]
#     --repo PATH       checkout to build (default: git root of cwd)
#     --udid UDID       the iPhone (default: $SIM_UDID, else the only one plugged in)
#     --build CMD       build command, run from the repo root (default: the config's
#                       `- **release build**: `...`` line)
#     --app PATH        the built .app (default: the config's `- **release artifact**:` line)
#
# Then: rig-check.sh --udid <phone> - RIG OK only while the phone still holds this install
# AND the tree still has the content it was built from.
#
# Exit: 0 = built, installed, recorded. 1 = the build failed, the tree changed during it,
#       the artifact is missing / another app / has no main.jsbundle, the install failed.
#       2 = could not start (a bad flag, a config gap, no single phone).

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../lib/native.sh"

REPO=""; UDID="${SIM_UDID:-}"; BUILD_CMD=""; ART=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --repo|--udid|--build|--app) [ "$#" -ge 2 ] || { echo "$1 needs a value" >&2; exit 2; } ;;
  esac
  case "$1" in
    --repo)  REPO="$2"; shift 2 ;;
    --udid)  UDID="$2"; shift 2 ;;
    --build) BUILD_CMD="$2"; shift 2 ;;
    --app)   ART="$2"; shift 2 ;;
    -h|--help) sed -n '2,36p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

if [ -z "$REPO" ]; then
  REPO="$(git rev-parse --show-toplevel 2>/dev/null || true)"
  [ -n "$REPO" ] || { echo "not in a git repo and no --repo given" >&2; exit 2; }
fi
[ -d "$REPO" ] || { echo "--repo is not a directory: $REPO" >&2; exit 2; }
REPO="$(cd "$REPO" && pwd -P)"

CONFIG="$(nv_config_for "$REPO")"
[ -n "$BUILD_CMD" ] || BUILD_CMD="$(nv_config_line "$CONFIG" "release build")"
[ -n "$ART" ] || ART="$(nv_config_line "$CONFIG" "release artifact")"
[ -n "$BUILD_CMD" ] || { echo "no build command: pass --build or add '- **release build**: \`<command>\`' to $CONFIG" >&2; exit 2; }
[ -n "$ART" ] || { echo "no artifact: pass --app or add '- **release artifact**: \`<path to the .app>\`' to $CONFIG" >&2; exit 2; }
ARTIFACT="$(nv_abs "$REPO" "$ART")"; ARTIFACT="${ARTIFACT%/}"
case "$ARTIFACT" in *.app) ;; *) echo "the artifact must be a .app for a device, got $ARTIFACT" >&2; exit 2 ;; esac
APP_ID="$(nv_app_id "$CONFIG" ios)"
[ -n "$APP_ID" ] || { echo "no bundle id in $CONFIG - add '- **bundle id**: \`com.example.app\`'" >&2; exit 2; }
RECORD="$(nv_record_path "$REPO")" || { echo "$REPO is not a git checkout - the record lives in its git dir" >&2; exit 2; }

if [ -z "$UDID" ]; then
  PHONES="$(xcrun devicectl list devices 2>/dev/null | awk '/physical/ && /connected/' | grep -oE '[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}' || true)"
  N="$(printf '%s\n' "$PHONES" | grep -c . || true)"
  [ "$N" -eq 1 ] || { echo "$N iPhones connected and neither --udid nor SIM_UDID names one" >&2; exit 2; }
  UDID="$PHONES"
fi
RECORD="$RECORD-release-$UDID"

echo "repo:     $REPO @ $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo '(no commit)')"
echo "app:      $APP_ID on iPhone $UDID"
echo "artifact: $ARTIFACT"

FP="$(nv_fingerprint "$REPO")"
echo "tree:     fingerprint ${FP:0:12}"
echo "build:    $BUILD_CMD"
echo
T0="$(date +%s)"
(cd "$REPO" && bash -c "$BUILD_CMD")
RC=$?
T1="$(date +%s)"
echo
[ "$RC" -eq 0 ] || { echo "BUILD FAILED (exit $RC after $((T1 - T0)) s) - nothing installed, the record is unchanged"; exit 1; }
FP_AFTER="$(nv_fingerprint "$REPO")"
if [ "$FP_AFTER" != "$FP" ]; then
  echo "BUILD NOT RECORDED: the tree changed while it built (${FP:0:12} -> ${FP_AFTER:0:12}) - the app"
  echo "  cannot be tied to one tree. Build again once nothing edits the checkout."
  exit 1
fi
[ -d "$ARTIFACT" ] || { echo "BUILD PRODUCED NO APP at $ARTIFACT"; exit 1; }
# The build must be newer than its start: a failed step that left an old .app in place
# would otherwise be recorded as this tree's build.
[ "$(stat -f %m "$ARTIFACT/main.jsbundle" 2>/dev/null || echo 0)" -ge "$T0" ] || {
  echo "NOT A FRESH RELEASE BUILD: $ARTIFACT/main.jsbundle is missing or older than this build's start -"
  echo "  a Debug build has no embedded bundle, and an old one is not this tree's."; exit 1; }
BID="$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$ARTIFACT/Info.plist" 2>/dev/null || true)"
[ "$BID" = "$APP_ID" ] || { echo "WRONG ARTIFACT: $ARTIFACT is '$BID', the config's app is '$APP_ID'"; exit 1; }
JS_SHA="$(nv_hash_local "$ARTIFACT/main.jsbundle")"
echo "BUILT in $((T1 - T0)) s - main.jsbundle ${JS_SHA:0:12}, tree ${FP:0:12}"

# --- install, then read which container the phone gave it ---------------------------------
xcrun devicectl device install app --device "$UDID" "$ARTIFACT" >/dev/null 2>&1 \
  || { echo "INSTALL FAILED on $UDID (xcrun devicectl device install app)"; exit 1; }
J="$(mktemp -t release-apps)"
xcrun devicectl device info apps --device "$UDID" --bundle-id "$APP_ID" --json-output "$J" >/dev/null 2>&1
CONTAINER="$(python3 -c 'import json,sys,urllib.parse
try:
    a=json.load(open(sys.argv[1]))["result"]["apps"][0]; print(urllib.parse.unquote(a["url"]).replace("file://",""))
except Exception: pass' "$J")"
rm -f "$J"
[ -n "$CONTAINER" ] || { echo "INSTALLED, but devicectl names no $APP_ID on $UDID afterwards - nothing recorded"; exit 1; }
nv_record_write "$RECORD" "kind=rn-release" "app_id=$APP_ID" "device=$UDID" "artifact=$ARTIFACT" \
  "fingerprint=$FP" "jsbundle_sha=$JS_SHA" "head=$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null)" \
  "built_at=$T1" "installed_at=$(date +%s)" "container=$CONTAINER" \
  || { echo "could not write the record $RECORD" >&2; exit 1; }
echo "INSTALLED on $UDID as $CONTAINER"
echo "  Next: rig-check.sh --udid $UDID"
exit 0
