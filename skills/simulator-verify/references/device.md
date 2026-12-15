# Physical iPhone over USB

Read when the target is a phone on the cable. Everything in SKILL.md applies unchanged; this file is what differs. WebDriverAgent on the phone (`wda-device.sh`, the pinned version, the keyboard patch) is in `wda.md`.

## The same loop on a phone (verified 2026-09-25, iPhone 12 / iOS 27)

Everything above and below applies to a phone on the USB cable, with the same scripts and the same commands. The scripts tell a phone from a simulator by **the shape of the udid** (`0000XXXX-<16 hex>` from `xcrun devicectl list devices`, against a simulator's 8-4-4-4-12), never by a flag somebody has to remember, and switch the plumbing underneath:

| | simulator | physical iPhone |
|---|---|---|
| identity | `SIM_UDID=<sim udid>` | `SIM_UDID=<phone udid>` (same variable; with no simulator booted and one phone plugged in it is picked by itself) |
| lifecycle (`launch`/`relaunch`/`terminate`/`openurl`) | `xcrun simctl` | `xcrun devicectl` (`process launch --terminate-existing <bundle> -- <args>`, the `--` keeps devicectl from eating `-RCT_jsLocation`; `process openURL <url>`; terminate by pid) |
| WebDriverAgent | xctrunner on the sim, auto-started, port owner = the sim's process path | `xcodebuild test` on the phone + an `iproxy <port> 8100 -u <udid>` tunnel, brought up by **`scripts/wda-device.sh <udid> --team <id>`** (never auto-started - it is a minutes-long test run); `WDA_PORT` derives itself from the tunnel that names the udid; a sim's port is refused with the tunnel's port named |
| geometry / bounds check | `simctl getenv` | WDA `/wda/screen` |
| `screenshot` | `simctl io` | `devicectl device capture screenshot` (WDA's own `/screenshot` returned a stale frame on a device) |
| `type` | one request per string | **one character per request, 0.35 s apart** - a burst drops characters (`5125550199` arrived as `(519) 9`); `SIMUI_TYPE_DELAY` forces this on a sim too |
| `rig-check.sh` | marker read from the simulator log | marker read over Metro's CDP inspector (`read-rn-logs-cdp.py --device iPhone`); the launch carries `-RCT_jsLocation <mac-usb-address>:<port>` because the phone cannot reach `localhost` |
| JS console | `read-rn-logs-cdp.py` | the same, with `--device iPhone --exact-device` - a phone registers on Metro as plain `iPhone`; without `--exact-device` a phone that is not on Metro (an unanswered 'Local Network' prompt) falls back to the substring match and a simulator on the same Metro answers for it. `rig-check.sh` passes it, says when the phone is not on Metro, and names every other app attached to that Metro (a reload reaches them too) |

`rig-check.sh --udid <phone udid>` is the same gate as on a simulator and passes in ~12 s. What it cannot see on a phone it says instead of guessing: whether the binary embeds a `main.jsbundle`, and when it was built. The Mac's address on the USB link (`169.254.x.x`) is derived from the phone's existing connection to Metro, else from the only link-local interface; `--host` overrides.

Two device-only traps, both silent:
- **A fresh install waits on the iOS "Local Network" prompt.** The first launch after every uninstall + install sits on the launch screen with zero requests to Metro and zero errors anywhere until Allow is tapped; an install OVER the existing app keeps the permission. With WDA up no human is needed: `$S do '?alert wait 20' '?alert accept'` presses **Allow** (verified 2026-09-29 on the iPhone 12, iOS 27: rig-check RIG OK right after). The fresh install is also logged out. `rig-check.sh` names the prompt when the phone holds no connection to Metro.
- **System modals on the phone, who clears them.** An iOS alert the app raises (Local Network, and by the same WDA call other permission prompts) goes through `$S alert` / `alert accept` / `alert dismiss`; read its text first, because `accept` presses whichever button WDA treats as the accepting one - only the Local Network case is verified, so for a prompt with three buttons (location, photos) confirm the pressed one with a screenshot or tap the button by its label from `$S elements`. The one modal WDA cannot clear is *Enter iPhone Passcode for "XCTest" - Enable UI Automation*: it appears before automation exists, so a human types the passcode.
- **`-RCT_jsLocation` loses to `ip.txt` only when that file lists MORE than one candidate.** A device build carries `ip.txt` with the Mac's address(es); the measured app's custom `AppDelegate.bundleURL()` probes the candidates only when there are several, and with a single line (the usual case) the launch flag wins - measured: the phone loaded from the USB link address (`169.254.x.x:8081`) with `ip.txt` naming the WiFi one (`192.168.x.x`).

The per-repo `config.md` records the phone's udid, the Apple team whose Xcode-managed profile lists it, the runner bundle id, the tunnel port and the build recipe (a device build needs a provisioning profile, so the bundle id and configuration may differ from the simulator's).

## -RCT_jsLocation and ip.txt on a device

- **On a physical device the same flag works, with one documented exception.** A device build carries an `ip.txt` inside its bundle holding the Mac's address (`react-native-xcode.sh` writes it only when `PLATFORM_NAME` is not a simulator - which is why a simulator build never has one). Stock `RCTBundleURLProvider` prefers `jsLocation` over that file but drops it whenever its own packager-reachability probe fails; an app with a custom `bundleURL()` in its AppDelegate may read `ip.txt` FIRST and overwrite `jsLocation` - the app this was measured on does so only when `ip.txt` lists MORE than one candidate. With a single line the flag wins (measured 2026-09-25: loaded from the USB address with `ip.txt` naming the WiFi one). `rig-check.sh` passes the flag on a phone by itself, with the Mac's USB address; before relying on it in another app, read that app's `bundleURL()`.

## Logs from a phone

**An HTTP probe, when the log channel is not usable** (technique 3 in `measurement.md`). `console.log` is only worth instrumenting if you can read it back. On a **physical device** `idevicesyslog` never relays it (New Architecture + Hermes send JS logs to the DevTools inspector only), but the CDP tap (`read-rn-logs-cdp.py`, see `measurement.md`) reads them as long as the phone loads its JS from this Metro (`read-rn-logs-cdp.py --device iPhone`, verified 2026-09-25); a phone running an embedded bundle has no inspector target at all. The other case for a probe is a large payload on any target - a whole element tree or a serialized object gets truncated and line-wrapped into something you cannot parse.

An embedded bundle may also have `console.log` stripped at build time: check the tag is in it before relying on any JS log (`measurement.md`, technique 2, "Embedded bundle").

**Native logs from a physical device**, when the question is about the OS rather than about JS (audio session state, permissions, CoreAudio):
```sh
xcrun devicectl device process launch --console --terminate-existing --device <udid> <bundle-id>
```
`xcrun devicectl device console` does not exist - it fails with `Error: Unknown option '--device'`. `idevicesyslog -u <udid>` is the other channel and picks up native `NSLog` from libraries, but not RN's `console.log`.

## A Release build on the phone

A Release build carries its JS as `main.jsbundle` and never talks to Metro, so the Metro marker cannot prove it. Build and install it with `$SV/release-build.sh --udid <phone> [--build '<command>'] [--app <path to the .app>]` (or the config lines `- **release build**: \`...\`` and `- **release artifact**: \`...\``). It refuses a build during which the tree changed and an `.app` whose `main.jsbundle` is missing or older than the build's start, installs with `devicectl`, and records in the checkout's git dir the tree fingerprint and the bundle container path the phone gave this install. `rig-check.sh --udid <phone>` then says `RIG OK - the phone runs a Release build of <repo> as it is now` only while both still hold, after a clean launch that stays alive `--settle` s; an edit to the tree since the build is `RIG DEAD` naming the rebuild, and an install over it (any other build) makes the record void. The container path is the proof because every install gets a new one - three installs of the same `.app` on an iPhone 12 gave three paths (2026-12-04); `devicectl` cannot copy an app bundle off the phone, so the bundle itself is never read back.

## Never start the WDA test run by hand

Bring WebDriverAgent up on a phone only through `$SV/wda-device.sh`, also when it refuses - fix or report the refusal instead. A hand-written `screen` + `xcodebuild test` gets neither `-collect-test-diagnostics never` nor the reaper, and on 2026-12-03 such a run (started because the script then refused a Wi-Fi-only phone) left a `devicectl diagnose` collector that wedged `ps`, `lsof` and every new terminal on the Mac the next morning. `$SV/diagnose-guard.sh --install` is the Mac-wide net for runs that bypass the script anyway (`--status` shows whether it is loaded).

## WebDriverAgent over Wi-Fi (no cable)

A phone paired with this Mac over the network (`xcrun devicectl list devices` shows it with nothing on USB) has no `iproxy` tunnel to reach. `$SV/wda-device.sh <udid> --wifi --team <id>` starts the same test run without `iproxy` and records the address the run itself prints (`ServerURLHere->http://<phone-ip>:8100`) in `~/.cache/wda-device/wda-<udid>.url`; `--status` and `--stop` find that run by the file, and a plain USB start on a phone that is not plugged in names `--wifi` when the phone is paired. The driver needs no flag: when the phone has no tunnel, `sim-ui.sh` and its Python helpers use the recorded address and print a NOTE saying so. `WDA_URL=http://<phone-ip>:8100` points them at an address by hand, with a WARN when that address is not the one recorded for `SIM_UDID` (which phone it drives is then unverified).

- The phone answers on its Wi-Fi address even for a run started over USB: on 2026-12-04 a USB-started run on an iPhone 12 printed `ServerURLHere->http://<phone-ip>:8100`, and `foreground`, `elements` and `rotate` through `WDA_URL` drove it with the cable still in.
- The same "Enter iPhone Passcode for XCTest - Enable UI Automation" prompt appears on a fresh run, and a human has to type the passcode on the phone (see the header of `wda-device.sh`). The phone stays unlocked and on the same network as the Mac.
- `record` on a phone captures the screen the phone offers over USB (`ios-screen-record.swift`), not through WebDriverAgent; with no cable it ends with `NO-DEVICE`.
- Verified end to end on 2026-12-04 with the cable out: `--wifi` (with the `--bundle-id` the team's profile names) came up in 20 s, and `foreground`, `elements` and `rotate` ran with no `WDA_URL`, each printing the Wi-Fi NOTE. `--stop` ends a USB run whose cable has already been pulled - it asks nothing of the phone.
- **What a run leaves behind.** `--stop` and a fresh start end this phone's `xcodebuild` WDA run and `iproxy` by pid after quitting their screens and check they are gone (a run once outlived its screen by three days, 2026-12-14). Every run's test log (an `.xcresult` under `~/.cache/wda-device/DerivedData/Logs/Test`, ~25 MB per minute of driving) is removed by a later `--stop` or start once no process has it open and nothing in it changed for an hour (`WDA_RESULT_MIN_AGE`). `--status`, a start that finds WDA up and `rig-check.sh` print a WARN when the live run's log passes `WDA_LOG_CAP_MB` (2048): restart the run when nothing drives it.
