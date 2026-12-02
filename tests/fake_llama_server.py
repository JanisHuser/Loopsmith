#!/usr/bin/env python3
"""Stands in for llama-server: same CLI flags, serves /health and forwards chat to the mock LLM."""
import argparse
import json
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ap = argparse.ArgumentParser()
ap.add_argument("-m"); ap.add_argument("--port", type=int); ap.add_argument("--alias"); ap.add_argument("--api-key")
ap.add_argument("--host"); ap.add_argument("-c"); ap.add_argument("-ngl"); ap.add_argument("--n-cpu-moe")
ap.add_argument("--jinja", action="store_true")
a, extra = ap.parse_known_args()
print(f"fake llama-server: loading model {a.m} (alias {a.alias}) extra={extra}", flush=True)
time.sleep(2)
print("main: server is listening", flush=True)


class H(BaseHTTPRequestHandler):
    def log_message(self, *x):
        pass

    def _json(self, code, d):
        b = json.dumps(d).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def _auth(self):
        return not a.api_key or self.headers.get("Authorization") == f"Bearer {a.api_key}"

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"status": "ok"})
        if not self._auth():
            return self._json(401, {"error": "bad key"})
        return self._json(200, {"data": [{"id": a.alias}]})

    def do_POST(self):
        if not self._auth():
            return self._json(401, {"error": "bad key"})
        body = self.rfile.read(int(self.headers["Content-Length"]))
        req = urllib.request.Request("http://127.0.0.1:8081/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            self._json(200, json.loads(r.read()))


ThreadingHTTPServer(("0.0.0.0", a.port), H).serve_forever()
