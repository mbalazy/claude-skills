# sound-gate.sh - volume 0, READ BACK, before anything this skill launches (sourced, never run).
#
# Shared by rig-check.sh, android-rig-check.sh, native-rig-check.sh, sim-ui.sh and
# android-ui.sh: each calls a gate right before it starts or brings up an app, and refuses
# to go on when the gate fails. A rule in SKILL.md was not enough - it was broken three
# times (2026-11-27, 2026-12-08, 2026-12-09), the last time by a session that DID set the
# volume, trusted the set command's own echo "Volume: 0", and opened a workout that played.
#
# iOS simulator - what was measured on 2026-12-09 (Xcode 27, iPhone 17 sim, 5 boots):
#   - a `devicectl device settings audio --volume 0` issued 5-7 s after `simctl boot` read
#     back 0 and was gone again before 16-18 s: the simulator resets its volume to 60 once,
#     early in its boot, and a set before that reset is lost. Every set after it held (60 s
#     and more, through app launches and terminations).
#   - `devicectl device info audio` is not a reliable read early in a boot: it said
#     "Volume: 0" at +5 s and +11 s while the simulator's own AVAudioSession.outputVolume
#     was 0.6. Read from inside the simulator (lib/sound-probe.swift via simctl spawn), the
#     volume is what the app gets. Once settled, both reads agreed on every value.
# So the gate waits until the simulator has been up SV_SOUND_SETTLE seconds (default 45,
# the latest reset seen was before 25 s), reads the in-simulator volume, sets 0 when it is
# not 0, and reads again - up to three sets. A read of 0 is the only pass.
#
# Android (emulator or phone): STREAM_MUSIC must read `Muted: true` in `dumpsys audio`.
# `input keyevent 164` is a TOGGLE (measured 2026-12-09 on API 36: true -> false -> true),
# so it is sent only after a read that says false, and read again after each send.
# `cmd media_session volume --set 0` is NOT a mute (it stops at 1, measured 2026-12-08).
#
# Exception: SV_ALLOW_SOUND=1 (or a script's --allow-sound) - only when the user said so in
# this session or the ticket under test is about sound. The gate then says it did nothing.
#
# Each gate sets SG_LINE (one line for the output) and, on failure, SG_REASON; returns 0
# when the device is silent (or the exception is on), 1 when it could not be made silent.

SG_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SG_LINE=""; SG_REASON=""

sg_allowed() {
  if [ "${SV_ALLOW_SOUND:-}" = 1 ]; then
    SG_LINE="sound:   NOT GATED - sound allowed (SV_ALLOW_SOUND=1 / --allow-sound: the user's call or a sound ticket)"
    return 0
  fi
  return 1
}

# Seconds the simulator UDID has been booted (its launchd_sim's elapsed time), or nothing.
sg_sim_age() {
  ps -axo etime=,command= 2>/dev/null | awk -v u="$1" '
    index($0, "launchd_sim") && index($0, "/Devices/" u "/") {
      t = $1; d = 0                      # etime: [[dd-]hh:]mm:ss
      if (t ~ /-/) { split(t, x, "-"); d = x[1]; t = x[2] }
      n = split(t, a, ":"); s = 0
      for (i = 1; i <= n; i++) s = s * 60 + a[i]
      print d * 86400 + s; exit }'
}

# Path of the built probe, building it once per source content (~7 s); nothing if it
# cannot be built. SG_PROBE overrides (tests: a path, or "none" for no probe).
sg_probe() {
  if [ -n "${SG_PROBE:-}" ]; then [ "$SG_PROBE" != none ] && echo "$SG_PROBE"; return 0; fi
  local src="$SG_LIB_DIR/sound-probe.swift" home="${SOUND_GATE_HOME:-$HOME/.cache/sound-gate}" sha bin arch
  sha="$(shasum -a 256 "$src" 2>/dev/null | cut -c1-12)"; [ -n "$sha" ] || return 0
  arch="$(uname -m)"; bin="$home/sound-probe-$sha-$arch"
  if [ ! -x "$bin" ]; then
    mkdir -p "$home" 2>/dev/null || return 0
    xcrun -sdk iphonesimulator swiftc -target "$arch-apple-ios15.0-simulator" -O "$src" -o "$bin.tmp.$$" >/dev/null 2>&1 \
      && mv -f "$bin.tmp.$$" "$bin" || { rm -f "$bin.tmp.$$"; return 0; }
  fi
  echo "$bin"
}

# sg_ios_sim UDID - see the header. Physical iPhones are not gated here: their volume is
# the person holding them (the callers say so in their output).
sg_ios_sim() {
  local udid="$1" settle="${SV_SOUND_SETTLE:-45}" age wait probe pv dc dcout sets=0 i
  SG_LINE=""; SG_REASON=""
  sg_allowed && return 0
  age="$(sg_sim_age "$udid")"
  if [ "$settle" -gt 0 ] 2>/dev/null; then
    [ -n "$age" ] || age=0   # unknown age: assume a fresh boot, the wait is the safe side
    if [ "$age" -lt "$settle" ]; then
      wait=$((settle - age))
      echo "sound gate: $udid booted ${age}s ago - waiting ${wait}s for its boot-time volume reset (a volume set before it is lost)" >&2
      sleep "$wait"
    fi
  fi
  probe="$(sg_probe)"
  for i in 1 2 3 4; do
    pv=""
    [ -n "$probe" ] && pv="$(xcrun simctl spawn "$udid" "$probe" 2>/dev/null | sed -n 's/^outputVolume=//p' | head -1)"
    dcout="$(xcrun devicectl device info audio --device "$udid" 2>&1)"
    dc="$(printf '%s\n' "$dcout" | sed -n 's/^[[:space:]]*Volume:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -1)"
    if [ -z "$dc" ] && [ -z "$pv" ]; then
      SG_REASON="the volume of simulator $udid cannot be read (devicectl device info audio: $(printf '%s\n' "$dcout" | grep -m1 -iE 'error|unknown|not supported' || echo 'no Volume line')) - this Xcode may have no per-simulator volume; do not launch an app that can play without the user's OK"
      return 1
    fi
    if [ -n "$pv" ]; then
      if awk -v v="$pv" 'BEGIN { exit !(v + 0 == 0) }'; then
        SG_LINE="sound:   0 - read inside the simulator (outputVolume $pv, devicectl Volume ${dc:-?})$([ "$sets" -gt 0 ] && echo ", after $sets set(s)")"
        return 0
      fi
    elif [ "$dc" = 0 ]; then
      SG_LINE="sound:   0 - devicectl Volume 0 (the in-simulator probe could not be built or run; devicectl alone is trusted only on a settled boot)$([ "$sets" -gt 0 ] && echo ", after $sets set(s)")"
      return 0
    fi
    [ "$i" -eq 4 ] && break
    xcrun devicectl device settings audio --device "$udid" --volume 0 >/dev/null 2>&1
    sets=$((sets + 1))
    sleep 1
  done
  SG_REASON="simulator $udid is NOT silent after $sets volume sets (in-simulator outputVolume ${pv:-unread}, devicectl Volume ${dc:-unread}) - nothing launched. Read it again: xcrun devicectl device info audio --device $udid"
  return 1
}

# STREAM_MUSIC's Muted flag in dumpsys audio: true, false or nothing.
sg_android_muted() {
  "$1" -s "$2" shell dumpsys audio </dev/null 2>/dev/null | tr -d '\r' \
    | awk '/^- STREAM_MUSIC:/ { f = 1; next } f && /Muted:/ { print $2; exit } f && /^- / { exit }'
}

# sg_android ADB SERIAL - see the header.
sg_android() {
  local adb="$1" serial="$2" m sends=0 i
  SG_LINE=""; SG_REASON=""
  sg_allowed && return 0
  for i in 1 2 3 4; do
    m="$(sg_android_muted "$adb" "$serial")"
    case "$m" in
      true)
        SG_LINE="sound:   media muted - dumpsys audio STREAM_MUSIC Muted: true$([ "$sends" -gt 0 ] && echo ", after $sends mute key press(es)")"
        return 0 ;;
      false) ;;
      *) SG_REASON="the media volume of $serial cannot be read (no STREAM_MUSIC Muted line in dumpsys audio) - nothing launched; do not start an app that can play without the user's OK"
         return 1 ;;
    esac
    [ "$i" -eq 4 ] && break
    "$adb" -s "$serial" shell input keyevent 164 </dev/null >/dev/null 2>&1
    sends=$((sends + 1))
    sleep 1
  done
  SG_REASON="$serial is NOT muted after $sends mute key presses (dumpsys audio STREAM_MUSIC Muted: $m) - nothing launched"
  return 1
}
