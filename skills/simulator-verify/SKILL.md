---
name: simulator-verify
description: Verify a view or feature of a React Native / Expo app or a native iOS / Android app (Swift, Kotlin - no Metro) on a live device - iOS simulator, iPhone over USB, Android emulator or Android phone over USB. Proves the app runs the tree under test (rig check), launches the dev build, navigates to the target screen, reads the accessibility element tree (WebDriverAgent on iOS, UiAutomator2 on Android) and a screenshot, and reports PASS or concrete discrepancies. Use after implementing UI, as the verification step inside a feature or bugfix flow, or when the user says "/simulator-verify", "check it on the simulator", "check it on the emulator", "check it on the phone", "verify screen X", "does it work on Android". Generic across RN/Expo and native projects; reads per-repo config from .simulator-verify/.
---

# simulator-verify

Reusable verification atom for any React Native / Expo app, or a native app without Metro (Swift / Kotlin - `references/native.md`), on the iOS simulator or an Android emulator. Confirms a screen or feature renders and behaves correctly by observing the running app, not by reading code. Called standalone, or as the verify step inside a feature / bugfix flow.

The skill is generic: everything app-specific (bundle id, device, Metro port, screen map, deep links) lives in the per-repo config, never in here.

## Scripts and where they live

`<skill-dir>` is the directory holding this SKILL.md (user-wide `~/.claude/skills/simulator-verify` or a project's `.claude/skills/simulator-verify`). Every command below uses

```sh
SV=<skill-dir>/scripts      # absolute path; works from any cwd and any worktree
S=$SV/sim-ui.sh
```

| script | what for |
|---|---|
| `$SV/rig-check.sh` | proves the app runs the code you are testing (Rig gate) |
| `$SV/sim-ui.sh` | the driver (WebDriverAgent + `simctl` / `devicectl`); no args = command list |
| `$SV/rn-devtools.mjs` | the app's JS runtime: eval, React component tree, JS network log |
| `$SV/wda-sim.sh` | WebDriverAgent on a simulator (`ensure <udid> --port <p>` = install + start + proof) |
| `$SV/wda-device.sh` | WebDriverAgent on a physical iPhone over USB, or over Wi-Fi with `--wifi` |
| `$SV/read-rn-logs-cdp.py`, `$SV/read-rn-logs.sh` | JS console logs (CDP for RN >= 0.77, os_log before) |
| `$SV/measure-*.py`, `$SV/probe-collector.py` | pixel measurement and instrumentation |
| `$SV/simbench.sh`, `$SV/regress.sh`, `$SV/test-wda-diagnostics.sh` | only when changing the driver itself |
| `$SV/test-rig-check.sh` | only when changing a rig check (`rig-check.sh`, `android-rig-check.sh`, `lib/rig-config.sh`): their setup paths on stubs, no device, ~15 s |
| `$SV/android-rig-check.sh` | the Rig gate on an Android emulator or phone |
| `$SV/android-ui.sh` | the Android driver (UiAutomator2 server + `adb`): the commands and exit codes of `sim-ui.sh`, plus `button BACK`; no launch arguments, `openurl` needs a package (`references/android.md`) |
| `$SV/uia2-server.sh` | the UiAutomator2 server on an emulator or phone (`ensure` = install + start + proof, before the first `android-ui.sh` call) |
| `$SV/android-regress.sh` | only when changing the Android driver itself |
| `$SV/native-build.sh` | a NATIVE app (config `app type: native`): build, install, record which tree the build is (`--install-only` puts the recorded build back) |
| `$SV/native-rig-check.sh` | the Rig gate of a native app - both rig checks hand over to it by themselves (`references/native.md`) |
| `$SV/release-build.sh` | an RN RELEASE build (embedded `main.jsbundle`) on a physical iPhone: build from the tree, install, record the tree and the install, so `rig-check.sh --udid <phone>` can vouch for it (`references/device.md`) |

The Metro port and the bundle id always come from `.simulator-verify/config.md` (`$PORT`, `$BUNDLE` below) - never from an example in this skill.

## Sound gate (before the first launch, every device, every run)

**Volume is 0 on every device you drive, always** - unless the user says otherwise in this session or the ticket under test is about sound. The user works (and takes calls) next to these machines; test audio is a broken requirement, not a nuisance.

**The scripts enforce it** (`lib/sound-gate.sh`): `rig-check.sh`, `android-rig-check.sh`, `native-rig-check.sh` and the drivers' `launch` / `relaunch` / `activate` / `openurl` read the volume back before they start anything, set it when it is not 0, read again, and refuse when it stays audible (`RIG DEAD: sound: ...`, driver exit 1). Every verdict and launch prints one `sound:` line saying what was read. So:

- **Launch apps only through the scripts.** A bare `xcrun simctl launch`, `simctl openurl`, `devicectl ... launch` or `adb shell am start` skips the gate - that is how the rule was broken three times.
- **iOS simulator:** the gate reads the volume INSIDE the simulator (`AVAudioSession.outputVolume`, a probe built once into `~/.cache/sound-gate`). `devicectl device info audio` alone is not a read early in a boot: it said `Volume: 0` while the simulator played at 0.6. A simulator also resets its volume once, early in its boot: a set 5-7 s after `simctl boot` read back 0 and was gone by 16-18 s (measured on 5 boots, 2026-12-09); every set after that held. So on a simulator booted less than 45 s ago (`SV_SOUND_SETTLE`) the gate first waits - it says so on stderr - and a fresh boot's first launch takes up to ~45 s longer. Never mute the Mac instead - it cuts the user's own call. An Xcode with no `devicectl ... audio` and no probe is refused: do not launch there without the user's OK.
- **Android emulator or phone:** STREAM_MUSIC must read `Muted: true` in `dumpsys audio`; the gate presses `input keyevent 164` only after a read that says false (it is a TOGGLE - never send it blind) and reads again. `cmd media_session volume --stream 3 --set 0` stops at 1, not 0 (API 36, 2026-12-08) - it is not a mute. Start an emulator with `-no-audio` as well. On a phone the gate touches media only; anything beyond that is the user's.
- **Physical iPhone:** the scripts do not gate it, and the two obvious tools do not work there (2026-12-14): `xcrun devicectl device info audio` fails on a phone ("Audio Output Device Selection" is not supported, error 1001), and `$S button VOLUME_DOWN` on the home screen moves the RINGER, not media - 17 presses left an app playing at full media volume. The read that works, before the first launch on a phone: open Control Center over WebDriverAgent (`$S drag <x near the right edge> 2 <same x> 400 0.3`), `$S screenshot`, look at the media slider - it must be empty - then `$S button HOME`. Not empty: do not launch, ask the person holding the phone to set media to 0. A voice or call feature of the app under test (a voice chat, a call screen) plays on the CALL volume, which media 0 does not silence: do not open it on a test device unless the ticket is about it.
- **The exception:** `--allow-sound` on a rig check, `SV_ALLOW_SOUND=1` for the drivers - only when the user said so in this session or the ticket is about sound. The `sound:` line then says `NOT GATED`.
- **After every check that started playback:** stop it (terminate the app, or confirm the pause in the tree) - never leave it "probably paused".
- A device the gate cannot silence is a device you do not drive: ask first.

## Setup gate (first thing, every run)

Look for `<repo-root>/.simulator-verify/config.md`. It holds everything project-specific: bundle id, scheme, device, Metro port, screen map, deep links, design system pointers.

- **Missing?** Copy `references/config-template.md` to `<repo-root>/.simulator-verify/config.md`, fill what you can infer from the repo (bundle id and scheme from the iOS project / `app.config.js`, Metro port from the start script), then ask the user to confirm the bundle id and device before driving anything. Also make sure `.simulator-verify/` is git-ignored - it accumulates real account data (test users, appointments, phone numbers) that must not be committed.
- **Present?** Read it first. Keep it current: whenever you learn a new screen, deep link, route or gotcha, append it there rather than to this skill.
- The app's dev build must be installed on a booted simulator; if it is not, or Metro is down, follow Cold start in `config.md`.
- **Native app (Swift / Kotlin, no Metro):** the config has an `app type` line set to `native`, plus a `build` and an `artifact` line, and everything about Metro, entry files and `-RCT_jsLocation` falls away. Read `references/native.md` before the first run.
- **Android emulator or phone:** set `ANDROID_SERIAL`, run `$SV/uia2-server.sh ensure`, and use `$SV/android-ui.sh` wherever this file says `$S` - without launch arguments (drop `-RCT_jsLocation`: the rig check points the app at its Metro) and with `openurl URL --package $PKG`; one Metro per emulator. Read `references/android.md` before the first Android run.

## Rig gate (second thing, every run) - no green rig check, no report

The simulator will happily run **different code than the tree you are testing** (an embedded `main.jsbundle`, a Metro serving another worktree, a stale binary, a persisted store) and every one of those produces a confident, false result. So before observing anything, prove your code reaches the running app:

```sh
$SV/rig-check.sh                                    # from the repo under test
$SV/rig-check.sh --reload                           # after a code change: keeps navigation state, needs the right --port
$SV/rig-check.sh --repo <worktree> --udid <udid> --port <n>
```

- `RIG OK` = your tree reaches the app. `RIG DEAD` names the cause it found (no sim, app not installed, embedded bundle, wedged Metro, no Metro for this tree, app terminated, JS throwing at load, JS/native skew) - read it before rebuilding anything.
- Exit **2** is never a dead rig: the check could not start. Either a question - several simulators booted and none identifiable, answer with `--udid` / `SIM_UDID` - or a setup gap it names in one line (no config, the template's placeholder still in the bundle id line, no entry file); fix that and re-run.
- **Native app** (config `app type: native`): the same commands. Both rig checks hand over to `native-rig-check.sh`, which proves by content that the installed app is byte for byte the build `native-build.sh` recorded for this tree as it is now - same `RIG OK` / `RIG DEAD` / exit 2. A code change reaches a native app only through `$SV/native-build.sh` (build + install + record), never a reload; then the rig check again. `--no-relaunch` keeps the running app. Verdicts and limits: `references/native.md`.
- **Android:** `$SV/android-rig-check.sh` (`--serial` / `ANDROID_SERIAL`, `--port`, `--repo`); same verdicts plus an embedded `index.android.bundle`, install consent pending, not debuggable, a locked screen (a PIN needs a person: `references/android.md`, "What only a person at the phone can do"). Its cold start sets the app's Metro host and leaves it set.
- **The gate:** on `RIG DEAD` fix the rig and re-run. Do not navigate, do not screenshot, do not report - never report an observation, PASS, FAIL or "the screen looks right" from a session whose rig check did not pass. Silence from instrumentation is a suspicion about the rig, never evidence about the code.
- Re-run it after anything that could swap what the app runs: a rebuild, a reinstall, a branch switch, a Metro restart.

What each verdict means: `references/rig-check.md`; the Metro, binary and store causes behind them: `references/gotchas.md`.

**One driver at a time.** WebDriverAgent holds one session per simulator and Metro lets one debugger hold an app: two sessions on one simulator take turns, they do not overlap (nothing locks this - see `references/driver.md`).

**Simulator, emulator or phone.** A physical iPhone on the USB cable is the same loop with the same scripts: put its udid in `SIM_UDID`. Read `references/device.md` before the first phone run. An Android emulator is the same loop with `android-ui.sh` and `android-rig-check.sh` (`references/android.md`); an Android phone on the USB cable runs the same driver and rig check, Metro through `adb reverse` (`references/android.md`, "A phone on the USB cable").

## Long checks go to the `device-check` agent

A check with a finished, written scenario that spans several screens, or one
scenario repeated on more than one device, costs the calling session thousands
of tokens of element trees and screenshots it never reads again. When the
`device-check` agent type exists on this machine (`~/.claude/agents/device-check.md`),
hand such a check to it - one agent per device, launched in one message when
there are several devices:

- **You** run the setup gate, the sound gate and the rig gate first, start the
  driver, and put in the prompt: the numbered criteria with expected results,
  the device (udid or serial), the app id and how to prove which code it runs,
  the starting state, and a folder for evidence.
- **The agent** returns PASS / FAIL / NOT RUN per criterion with evidence paths.
  It never builds, installs, edits or posts.
- **You** open the screenshot behind every verdict a fix or a report rests on.
  The agent's verdict is a reading, not proof.

A short check - one screen, a few taps - stays in this session: measured on
one eight-criterion screen the agent took 10 min 45 s against 4 min 25 s inline,
and saved about 7 thousand tokens of context. No such agent type: run the loop
below yourself.

## The loop

Run these phases in order. Each iteration of fix-and-recheck repeats observe -> assert.

### 0. Enumerate instances (FIRST for any reused / multi-instance component)

The most expensive miss is verifying ONE render site of a shared component - the bug lives in an instance you never opened. When the changed component lives in a shared components directory, renders via a `switch` / `map` / enum, or is imported by more than one screen, build an **instance checklist**: render sites (`grep -rn "<ComponentName>" src/`) and the variant axis (enum members the live flow can reach).

Verify every instance with a **different code path or layout context** - not every data permutation. Instances that disable the feature are marked **N/A explicitly**, never skipped silently. PASS requires every enumerated instance checked or N/A. For layout sweeps, instrument once (`references/measurement.md`) and read the numbers per instance.

### 1. Reach

- **Set `SIM_UDID`** (and `WDA_PORT` when not the default): with several simulators booted the driver refuses to pick one, and it refuses a WebDriverAgent port that belongs to another device. `$S devices` lists the booted ones.
- Launch by bundle id: `$S launch $BUNDLE` (foregrounds only); `$S relaunch $BUNDLE` after a code change. Never tap a home-screen icon.
- Navigate with `$S tapid ID` where the control has a testID, else `$S tap X Y` at the centre of its rect (points). Deep links via `$S openurl` only when `config.md` confirms the scheme AND one link was proven to reach JS (`references/gotchas.md`).
- **Run the whole known route in ONE `do` call** - every separate call costs a model round trip, most of a verification's time:

  ```sh
  $S do "relaunch $BUNDLE -RCT_jsLocation localhost:$PORT" \
        'waitid Home-title --timeout 60' \
        'tapid Home-search' 'waitid Search-input' \
        'typeid Search-input shoes' 'button ENTER' \
        'waitid Search-result-1 --timeout 30'
  ```

  `?step` may fail without aborting, `#` starts a comment, a step whose arguments contain spaces needs inner quotes. A batch stops at the first failing step and exits non-zero. Command reference and traps: `references/driver.md`.
- Once a route is known, write it into `config.md` next to the screen map.

### 2. Observe - text first, screenshot last

- **Never a bare `sleep` after a relaunch or a tap.** `waitid ID` (or `waitfor 'REGEX'` without a testID) returns the moment the thing is there and FAILS LOUDLY when it is not. `wait N` only when the pause IS the test.
- **A tap is not a checkpoint.** Follow it with `waitid` / `waitfor` on something only the new screen has, inside the same batch.
- **When the app has testIDs, wait, tap and type by testID** (`waitid`, `tapid`, `el`, `typeid`). Type with `typeid` - it reads the field back and fails on any difference; `type` reports "typed" whatever reached the field.
- **Never silence the driver** (no `2>/dev/null`, no `>/dev/null`): stderr carries refused taps and timed-out waits. Filter with `elements --grep` / `--names`; check the exit code of every step outside a batch.
- **No raw `curl` to WebDriverAgent** when the driver has the command.
- **After a failed batch, read what it printed** (front app + visible labelled elements) instead of spending a call on `elements` or a screenshot.
- **Prefer text to a screenshot** whenever text can answer: ~750 bytes against an ~870KB image, and every screenshot costs ~8 s of looking at it (`references/benchmarks.md`). Pick the cheapest command that answers the question:

  | question | command |
  |---|---|
  | is X on screen now / did the tap get there | `waitid X` (in the same batch as the tap) |
  | what does X say, what is in the field | `el X` |
  | what is on this screen, which ids | `elements --names` (`--all` for unlabelled containers) |
  | did the screen stop moving | `elements --settled` |
  | which app is in front | `foreground` |
  | which React component renders testID X (RN only) | `node $SV/rn-devtools.mjs tree --id X` |
  | what a store, global or flag holds (RN only) | `node $SV/rn-devtools.mjs eval EXPR` |
  | which requests the JS sent (RN only) | `node $SV/rn-devtools.mjs net start` ... `net read` |
  | what a native app logged | `log stream` / `logcat` (`references/native.md`) |
  | how does it LOOK - layout, spacing, colour, clipping | `screenshot`, and only then |

- An element you can see but the filtered tree lacks: `elements --all` - RN rows, pressables, glass and icon-only buttons usually live there as `type: "Other"` with an exact rect.
- One read right after a tap is a frame of an animation: assert transitions with `elements --settled` (two reads that agree).
- `elements` can mount the screen it reads: never use it to prove a screen was NOT mounted.

### 3. Assert

Check against the stated expectation:
- **Presence**: every element the feature requires is in the tree (correct label / type).
- **Behavior**: taps navigate / mutate state as intended - verified by a re-read, not assumed.
- **Visual**: screenshot matches design intent - layout, alignment, token-correct colors/spacing, no overflow or cut text.
- **No errors**: no error banner, no blank/crash screen, no red box.

When the eye is not enough, read the reference before reporting:
- alignment off by a point or two, overlap, collapse, a popover next to its trigger -> `references/measurement.md` (a number, never "looks ok"; never an anchored overlay from a screenshot alone);
- a state that is only reachable by creating real data, sending a code or paying -> `references/gotchas.md` "Reaching a state" (check what the flow fires and which backend the BUILD talks to first);
- input produced by **another app** (clipboard, share sheet, document or photo picker) -> the simulator cannot prove it: report the simulator result AND name the device check as outstanding (`references/gotchas.md` "What the simulator cannot prove").

Every bit of instrumentation (overlays, logs, hardcoded props, probes) comes out before the commit; `git status` clean.

### 4. Report

- **Rig first**: state that the rig check passed (marker seen). A report without it is not a result.
- **PASS**: what was verified and how (which elements, which navigation, which instances). If any part depends on input produced by another app, say the device check is still outstanding, add its step (one action, the expected result) to the feature's one plan file, and offer to lead it: the user writes "test" and gets one step per message in chat, never a file to read.
- **FAIL**: concrete, ordered list of discrepancies - element, expected vs actual, coordinates / screenshot reference. Enough for the calling flow to fix without re-observing.

## Leave nothing running (waiting, or done)

A simulator with the app idling on its home screen keeps about 1.75 cores busy, because its screen is rendered all the time; with the app terminated the same simulator costs under 0.1 core (`references/benchmarks.md`, "Simulator vs phone"). A warm boot costs about a minute of all cores, so shutting down a simulator you need again soon saves no CPU - it saves memory and spares the user guessing which simulator is still in use.

- **Waiting** (a build, a review, the user away) longer than a few minutes: `$S terminate $BUNDLE`. A long wait, or no next check planned: `xcrun simctl shutdown <udid>`.
- **Done**: shut down every simulator and emulator you booted (a simulator's WebDriverAgent goes with it), stop the Metro you started, end a phone's WebDriverAgent and `iproxy` with `$SV/wda-device.sh <udid> --stop`, and kill helper loops and pollers you started. Check each process is really gone - quitting a `screen` can leave its node or `iproxy` child alive.
- **Keeping something on purpose** (the user asked to look, an acceptance comes next): say so in the report - which device or server, who needs it, until when. A device left running without that line is one the user cannot tell is safe to shut down.
- Never shut down what another session started; name it in the report instead.

## Fallback (WDA unavailable)

If WebDriverAgent will not come up, read the driver's diagnostics first - they are a fix, not a fallback (an install command, or `$SV/wda-sim.sh ensure <udid> --port <p>`; on a phone `$SV/wda-device.sh <udid> --status`). Only then fall back to observe-only: `$S screenshot <scratchpad>/sv.png` (the session scratchpad directory) (or `xcrun simctl io booted screenshot`) and Read the PNG. Lifecycle commands (`launch`, `relaunch`, `terminate`, `openurl`, `screenshot`) never need WDA. Details: `references/wda.md`.

## References - read when...

| file | read when |
|---|---|
| `references/config-template.md` | creating `.simulator-verify/config.md` |
| `QUICKSTART.md` | the first run on a new machine or in a new app repo: config, driver, the first `RIG OK`, the five problems a first run meets |
| `references/rig-check.md` | a rig check is not `RIG OK`, or you need its flags (`--launch-arg`, `--no-jslocation`, `--host`) |
| `references/driver.md` | before your first batch in a session; a command surprised you; `rn-devtools.mjs` |
| `references/device.md` | the target is a physical iPhone |
| `references/native.md` | the app is native (Swift / Kotlin, no Metro): what the native rig check proves, config lines, verdicts, native logs |
| `references/android.md` | the target is an Android emulator or phone: setup, the phone on USB and what only a person there can do, rig check verdicts, iOS vs Android command differences, tested versions, what is unverified, pitfalls |
| `references/wda.md` | WebDriverAgent will not start, a new simulator, the pinned WDA version, updating WDA |
| `references/measurement.md` | pixel-level alignment, overlap / collapse, anchored overlays, reading logs and layout numbers out of the app |
| `references/gotchas.md` | a result surprised you; wrong Metro, stale binary, persisted store, deep links, typing traps, side effects, simulator limits |
| `references/executor.md` | (optional) you run inside a `pm run-epic` / `pm work` executor worker |
| `references/benchmarks.md` | the measured numbers behind the rules (dates, hardware, versions); before changing the driver |
| `references/history.md` | an old note mentions `mobile-mcp` |
