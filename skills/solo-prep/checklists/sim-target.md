# The device a `--sim` run drives

Read at SKILL.md Step 2.5. `<simulator-verify>` is the directory
`simulator-verify` next to this skill's own, `<prep>` this skill's.

**iOS simulator.** Settle the ONE simulator the run drives (`SIM_UDID`) and a WDA port
no other simulator holds (`WDA_PORT`), then run
`<simulator-verify>/scripts/wda-sim.sh ensure <SIM_UDID> --port <WDA_PORT>`
and require `WDA READY` - for a simulator created for this run above all,
which has no WebDriverAgent runner at all. `RIG OK` from `rig-check.sh`
proves the app, not WDA; both are needed. `WDA NOT READY` stops here with
its printed recovery step (install source, `wda-sim.sh build`, a free
port). Never uninstall or restart WDA on another session's simulator to
make this pass. `scripts/check-queue.py` re-proves it with
`--sim-udid/--wda-port` (or `SIM_UDID`/`WDA_PORT` in the environment) and
reports NOT READY without it.

**Android** (an RN queue on an emulator or
phone, or a native app whose config's `artifact` is an `.apk`): settle
`ANDROID_SERIAL` instead, run `ANDROID_SERIAL=<serial>
<simulator-verify>/scripts/uia2-server.sh ensure` and require `READY`;
`check-queue.py` re-proves it with `--android-serial/--u2-port`.
