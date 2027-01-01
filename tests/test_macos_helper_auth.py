"""Send the Swift helper's real requests to a local server, without Cocoa."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import pytest


SWIFTC = shutil.which("swiftc")
PACKAGE = Path(__file__).parents[1] / "aw_watcher_window"
SOURCE = (PACKAGE / "macos.swift").read_text()


# Linux runners have swiftc too, but not URLSession in Foundation
@pytest.mark.skipif(
    sys.platform != "darwin" or SWIFTC is None, reason="needs macOS and its Swift compiler"
)
def test_requests_send_the_authorization_header(tmp_path):
    models = SOURCE.split("struct NetworkMessage:", 1)[1].split("let dateFormatter", 1)[0]
    encoder = SOURCE.split("let formatter:", 1)[1].split("func compileExcludePattern", 1)[0]
    # everything between start() and the sender: createBucket and what it uses
    create = SOURCE.split("func start()", 1)[1].split("\n}\n", 1)[1].split("final class HeartbeatSender", 1)[0]
    send = SOURCE.split("func sendHeartbeatSingle(", 1)[1].split("class MainThing", 1)[0]
    program = tmp_path / "requests.swift"
    program.write_text(
        "import Foundation\nstruct NetworkMessage:" + models + "let formatter:" + encoder
        + create + "func sendHeartbeatSingle(" + send
        + """
var baseurl = CommandLine.arguments[1]
let bucketName = "bucket"
let clientName = "client"
let clientHostname = "host"
func debug(_ message: String) {}

@main
struct RequestTests {
  static func main() async throws {
    try await createBucket()
    let heartbeat = Heartbeat(timestamp: Date(), data: NetworkMessage(app: "Editor"))
    try await sendHeartbeatSingle(heartbeat, pulsetime: 1)
  }
}
"""
    )
    executable = tmp_path / "request-tests"
    subprocess.run(
        [SWIFTC, "-parse-as-library", str(PACKAGE / "macos_state.swift"), str(program), "-o", str(executable)],
        check=True,
    )

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            received.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % server.server_port
    env = {k: v for k, v in os.environ.items() if k != "AW_AUTHORIZATION"}
    try:
        for extra in ({"AW_AUTHORIZATION": "Bearer secret"}, {}):
            subprocess.run([str(executable), url], env={**env, **extra}, check=True, timeout=30)
    finally:
        server.shutdown()
        server.server_close()

    # bucket and heartbeat with the header, then both without
    assert received == ["Bearer secret", "Bearer secret", None, None]
