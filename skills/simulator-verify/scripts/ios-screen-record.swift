// ios-screen-record.swift - record the screen of a USB-attached iPhone to .mov files until
// SIGINT or SIGTERM. Video only: the phone's audio is never captured, so nothing plays on
// the Mac. Built and started by `sim-ui.sh record start` (swiftc, cached next to the
// driver's other caches); not meant to be run by hand.
//
//   ios-screen-record <udid> <out.mov> [<device name>] [--list]
//
// The capture device's uniqueID is not the udid, so with several phones plugged in the
// name `xcrun devicectl list devices` prints picks the screen; with one, it is that one.
// Writes <out>-00.mov, <out>-01.mov, ... iOS ends a recording when the phone's screen
// rotates ("Recording Stopped"), so a stop the recorder did not ask for starts the next
// segment. Prints "RECORDING <name>" once capture runs, "SEG <n> <seconds> <status>" per
// finished segment and "DONE" after the last one; exit 2 when no phone screen shows up.
//
// Why not `devicectl device capture screenshot` in a loop: each frame took ~1 s and loaded
// the phone so much that WebDriverAgent taps landed 5-10 s late (2026-12-03, 8 of 11 runs
// captured nothing but the screen before the tap).
import AVFoundation
import CoreMediaIO
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
let args = CommandLine.arguments
guard args.count >= 3 else {
  FileHandle.standardError.write("usage: ios-screen-record <udid> <out.mov> [<device name>] [--list]\n".data(using: .utf8)!)
  exit(64)
}
let udid = args[1].replacingOccurrences(of: "-", with: "").lowercased()
let out = URL(fileURLWithPath: args[2])
let listOnly = args.contains("--list")
let wantName = args.count > 3 && args[3] != "--list" ? args[3] : ""

// A USB iPhone's screen is offered as a capture device only after this opt-in.
var prop = CMIOObjectPropertyAddress(
  mSelector: CMIOObjectPropertySelector(kCMIOHardwarePropertyAllowScreenCaptureDevices),
  mScope: CMIOObjectPropertyScope(kCMIOObjectPropertyScopeGlobal),
  mElement: CMIOObjectPropertyElement(kCMIOObjectPropertyElementMain))
var allow: UInt32 = 1
CMIOObjectSetPropertyData(CMIOObjectID(kCMIOObjectSystemObject), &prop, 0, nil,
                          UInt32(MemoryLayout<UInt32>.size), &allow)

// The phone's SCREEN has modelID "iOS Device"; the Continuity "iPhone Camera" devices show
// up in the same discovery and are not the screen.
func screens() -> [AVCaptureDevice] {
  AVCaptureDevice.DiscoverySession(deviceTypes: [.external], mediaType: .muxed, position: .unspecified)
    .devices.filter { $0.modelID == "iOS Device" }
}
func pick(_ ds: [AVCaptureDevice]) -> AVCaptureDevice? {
  if let d = ds.first(where: { $0.uniqueID.replacingOccurrences(of: "-", with: "").lowercased().contains(udid) }) { return d }
  if !wantName.isEmpty, let d = ds.first(where: { $0.localizedName == wantName }) { return d }
  return ds.count == 1 ? ds[0] : nil
}

// Discovery is flaky unless the run loop turns and the connect notification is heard.
var found: AVCaptureDevice? = nil
let obs = NotificationCenter.default.addObserver(forName: AVCaptureDevice.wasConnectedNotification,
                                                 object: nil, queue: nil) { _ in found = pick(screens()) }
for _ in 0..<60 {
  if found == nil { found = pick(screens()) }
  if found != nil { break }
  RunLoop.main.run(until: Date().addingTimeInterval(0.25))
}
if listOnly {
  for d in screens() { print("screen", d.uniqueID, d.localizedName) }
  exit(found == nil ? 2 : 0)
}
guard let device = found else {
  let all = screens()
  print(all.isEmpty ? "NO-DEVICE: no iPhone screen offered over USB (is the phone plugged in, unlocked and trusting this Mac?)"
                    : "NO-DEVICE: \(all.count) iPhone screens offered and none matches \(args[1]): " +
                      all.map { "\($0.localizedName) \($0.uniqueID)" }.joined(separator: ", "))
  exit(2)
}

let session = AVCaptureSession()
let input: AVCaptureDeviceInput
do { input = try AVCaptureDeviceInput(device: device) } catch { print("NO-DEVICE: \(error.localizedDescription)"); exit(2) }
session.addInput(input)
let output = AVCaptureMovieFileOutput()
session.addOutput(output)
for c in output.connections { for p in c.inputPorts where p.mediaType == .audio { c.isEnabled = false } }

let start = Date()
var seg = 0
var stopping = false
func segURL(_ i: Int) -> URL {
  let base = out.deletingPathExtension().path
  return URL(fileURLWithPath: base + String(format: "-%02d.mov", i))
}

final class Delegate: NSObject, AVCaptureFileOutputRecordingDelegate {
  func fileOutput(_ fo: AVCaptureFileOutput, didFinishRecordingTo u: URL,
                  from c: [AVCaptureConnection], error: Error?) {
    print(String(format: "SEG %d %.2f %@", seg, Date().timeIntervalSince(start),
                 error?.localizedDescription ?? "ok"))
    if stopping { print("DONE"); exit(0) }
    seg += 1
    try? FileManager.default.removeItem(at: segURL(seg))
    output.startRecording(to: segURL(seg), recordingDelegate: self)
  }
}
let delegate = Delegate()

func requestStop() {
  if stopping { return }
  stopping = true
  if output.isRecording { output.stopRecording() } else { print("DONE"); exit(0) }
  // A segment that never finishes must not hang the caller.
  DispatchQueue.main.asyncAfter(deadline: .now() + 10) { print("DONE (stop timed out)"); exit(3) }
}
signal(SIGINT, SIG_IGN); signal(SIGTERM, SIG_IGN)
let sigs = [SIGINT, SIGTERM].map { s -> DispatchSourceSignal in
  let src = DispatchSource.makeSignalSource(signal: s, queue: .main)
  src.setEventHandler { requestStop() }
  src.resume()
  return src
}

session.startRunning()
RunLoop.main.run(until: Date().addingTimeInterval(1.5))
try? FileManager.default.removeItem(at: segURL(0))
output.startRecording(to: segURL(0), recordingDelegate: delegate)
print("RECORDING \(device.localizedName)")
withExtendedLifetime((obs, sigs)) { RunLoop.main.run() }
