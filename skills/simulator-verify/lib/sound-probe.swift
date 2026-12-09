// sound-probe.swift - prints the iOS simulator's own output volume, read from INSIDE it.
// Built and run by lib/sound-gate.sh (`xcrun simctl spawn <udid> <probe>`).
//
// `xcrun devicectl device info audio` is not a reliable read on its own: in the first
// seconds after a boot it answered "Volume: 0" while this probe read 0.6 (measured
// 2026-12-09). The session is never activated, so a probe run next to an app that plays
// does not interrupt it; reading outputVolume without activation tracked every
// devicectl set (0, 35, 60) in the same measurement.
import AVFoundation

print("outputVolume=\(AVAudioSession.sharedInstance().outputVolume)")
