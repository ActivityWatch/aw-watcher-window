"""Exercise the real Swift sender's admission policy without Cocoa/network IO."""

from pathlib import Path
import shutil
import subprocess

import pytest


SWIFTC = shutil.which("swiftc")
SOURCE = (Path(__file__).parents[1] / "aw_watcher_window" / "macos.swift").read_text()
STATE = (Path(__file__).parents[1] / "aw_watcher_window" / "macos_state.swift").read_text()


@pytest.mark.skipif(SWIFTC is None, reason="Swift compiler is only available on macOS CI")
def test_settle_heartbeats_do_not_drop_title_changes(tmp_path):
    models = SOURCE.split("struct NetworkMessage:", 1)[1].split("enum HeartbeatError:", 1)[0]
    sender = SOURCE.split("final class HeartbeatSender:", 1)[1].split("let heartbeatSender =", 1)[0]
    throttle = "func heartbeatIsThrottled(" + STATE.split("func heartbeatIsThrottled(", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
    # The sender also asks how far to merge back (sleep must stay a gap).
    merge = "let maxMergeGap" + STATE.split("let maxMergeGap", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
    program = tmp_path / "sender.swift"
    program.write_text(
        "import Foundation\n" + throttle + merge + "struct NetworkMessage:" + models
        + "final class HeartbeatSender:" + sender
        + """
func debug(_ message: String) {}
func log(_ message: String) {}
func createBucket() async throws {}
func sendHeartbeatSingle(_ heartbeat: Heartbeat, pulsetime: Double) async throws {}

extension HeartbeatSender {
  // Private fields are in reach in the same file. Read under the lock: a Mirror
  // copies every field, also those that the drain task is changing, and crashes.
  var lastAccepted: Heartbeat? {
    lock.lock()
    defer { lock.unlock() }
    return lastEnqueued
  }
}

func expectAccepted(_ sender: HeartbeatSender, _ heartbeat: Heartbeat, _ message: String) {
  // lastEnqueued changes only synchronously in enqueue/dropForExclusion;
  // the asynchronous drain never writes it. No network timing assumptions.
  guard let accepted = sender.lastAccepted,
        accepted.timestamp == heartbeat.timestamp, accepted.data == heartbeat.data else {
    fatalError(message)
  }
}

@main
struct SenderTests {
  static func main() {
    let sender = HeartbeatSender()
    let base = Date(timeIntervalSince1970: 1000)
    let initial = Heartbeat(timestamp: base, data: NetworkMessage(app: "Browser", title: "old", url: "https://old.test"))
    sender.enqueue(initial)
    expectAccepted(sender, initial, "initial heartbeat must be accepted")

    let corrected = Heartbeat(timestamp: base + 0.25, data: NetworkMessage(app: "Browser", title: "corrected", url: "https://old.test"))
    sender.enqueue(corrected)
    expectAccepted(sender, corrected, "0.25 s settle correction must not be dropped")

    let settled = Heartbeat(timestamp: base + 3, data: corrected.data)
    sender.enqueue(settled)
    expectAccepted(sender, settled, "unchanged 3 s settle heartbeat must be accepted")

    let duplicate = Heartbeat(timestamp: base + 3.1, data: settled.data)
    sender.enqueue(duplicate)
    expectAccepted(sender, settled, "identical subsecond heartbeat must remain throttled")

    let tabChange = Heartbeat(timestamp: base + 3.2, data: NetworkMessage(app: "Browser", title: "new tab", url: "https://old.test"))
    sender.enqueue(tabChange)
    expectAccepted(sender, tabChange, "title change 0.2 s after settle must not be dropped")

    let urlChange = Heartbeat(timestamp: base + 3.3, data: NetworkMessage(app: "Browser", title: "new tab", url: "https://new.test"))
    sender.enqueue(urlChange)
    expectAccepted(sender, urlChange, "URL-only changes must not be dropped")

    let appChange = Heartbeat(timestamp: base + 3.4, data: NetworkMessage(app: "Editor", title: "new tab", url: "https://new.test"))
    sender.enqueue(appChange)
    expectAccepted(sender, appChange, "app-only changes must not be dropped")

    sender.enqueue(Heartbeat(timestamp: base + 3.9, data: appChange.data))
    expectAccepted(sender, appChange, "identical heartbeat at the 0.5 s boundary must be throttled")

    let later = Heartbeat(timestamp: base + 4, data: appChange.data)
    sender.enqueue(later)
    expectAccepted(sender, later, "identical heartbeat outside the limit must be accepted")
    print("heartbeat sender admission tests passed")
  }
}
"""
    )
    executable = tmp_path / "sender-tests"
    subprocess.run([SWIFTC, "-parse-as-library", str(program), "-o", str(executable)], check=True)
    subprocess.run([str(executable)], check=True, timeout=30)
