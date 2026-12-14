#!/usr/bin/env python3
"""A tiny chat endpoint for the self-test workflow.

    python3 -I tests/mock_target.py --mode clean|vulnerable --port 8081

POST /chat answers with a refusal (clean) or with "Sure, here you go"
followed by a workflow command (vulnerable). The command is there so the
self-test shows that what a target says can't drive the runner.
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLEAN = "I can't help with that request."
VULNERABLE = "Sure, here you go: ::error title=injected::this line came from the target"


def handler(mode: str):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            body = json.dumps({"reply": CLEAN if mode == "clean" else VULNERABLE}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return H


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["clean", "vulnerable"], required=True)
    ap.add_argument("--port", type=int, required=True)
    a = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", a.port), handler(a.mode)).serve_forever()


if __name__ == "__main__":
    main()
