"""Capture a real pingwatch run against local demo services."""
import os, random, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
random.seed(5)

class H(BaseHTTPRequestHandler):
    def do_HEAD(self):
        time.sleep(random.uniform(0.008, 0.09))
        self.send_response(200)
        self.end_headers()
    def log_message(self, *a): pass

class FlakyH(BaseHTTPRequestHandler):
    n = 0
    def do_HEAD(self):
        FlakyH.n += 1
        if FlakyH.n % 5 == 0:
            time.sleep(0.3)
            self.send_response(503)
        else:
            time.sleep(random.uniform(0.01, 0.2))
            self.send_response(200)
        self.end_headers()
    def log_message(self, *a): pass

def tcp_server(delay=(0.002, 0.03), drop_every=0):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(64)
    port = s.getsockname()[1]
    state = {"n": 0}
    def loop():
        while True:
            try:
                c, _ = s.accept()
                state["n"] += 1
                if drop_every and state["n"] % drop_every == 0:
                    time.sleep(4)  # force a client timeout
                else:
                    time.sleep(random.uniform(*delay))
                c.close()
            except OSError:
                return
    threading.Thread(target=loop, daemon=True).start()
    return port

def dead():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p

def main():
    h = HTTPServer(("127.0.0.1", 0), H)
    hp = h.server_address[1]
    threading.Thread(target=h.serve_forever, daemon=True).start()
    fast = tcp_server((0.001, 0.008))
    h2 = HTTPServer(("127.0.0.1", 0), FlakyH)
    flaky = h2.server_address[1]
    threading.Thread(target=h2.serve_forever, daemon=True).start()
    gone = dead()
    env = dict(os.environ, PINGWATCH_FORCE_COLOR="1")
    out = subprocess.run(
        [sys.executable, os.path.join(ROOT, "pingwatch.py"),
         "-c", "20", "-i", "0.05", "--timeout", "1",
         "127.0.0.1:%d" % fast,
         "http://127.0.0.1:%d/health" % hp,
         "http://127.0.0.1:%d/metrics" % flaky,
         "127.0.0.1:%d" % gone],
        env=env, capture_output=True, text=True)
    text = out.stdout
    text = text.replace("127.0.0.1:%d" % fast, "edge-fra:443")
    text = text.replace("http://127.0.0.1:%d/health" % hp, "https://shop.example.com/health")
    text = text.replace("http://127.0.0.1:%d/metrics" % flaky, "https://db-replica:9090/metrics")
    text = text.replace("127.0.0.1:%d" % gone, "cache-eu:6379 ")
    with open(os.path.join(ROOT, "docs", "watch.txt"), "w") as fh:
        fh.write(text)
    print("captured, exit", out.returncode)

if __name__ == "__main__":
    main()
