import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pingwatch


class H(BaseHTTPRequestHandler):
    def do_HEAD(self):
        if self.path == "/up":
            self.send_response(200)
        elif self.path == "/sad":
            self.send_response(503)
        else:
            self.send_response(404)
        self.end_headers()
    def log_message(self, *a): pass


def tcp_server():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(32)
    def loop():
        while True:
            try:
                c, _ = s.accept(); c.close()
            except OSError:
                return
    threading.Thread(target=loop, daemon=True).start()
    return s.getsockname()[1]


def dead_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


class TestTarget(unittest.TestCase):
    def test_parse(self):
        t = pingwatch.Target("https://example.com/x")
        self.assertEqual(t.kind, "http")
        t = pingwatch.Target("db:5432")
        self.assertEqual((t.kind, t.addr), ("tcp", "db:5432"))
        t = pingwatch.Target("example.com")
        self.assertEqual(t.addr, "example.com:443")
        with self.assertRaises(ValueError):
            pingwatch.Target("   ")


class TestProbes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = HTTPServer(("127.0.0.1", 0), H)
        cls.hp = cls.http.server_address[1]
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.tp = tcp_server()
        cls.dp = dead_port()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()

    def test_tcp_up_down(self):
        ok, ms, err = pingwatch.probe_tcp("127.0.0.1:%d" % self.tp, 2)
        self.assertTrue(ok)
        ok, ms, err = pingwatch.probe_tcp("127.0.0.1:%d" % self.dp, 2)
        self.assertFalse(ok)
        self.assertIsNotNone(err)

    def test_http_200_up(self):
        ok, ms, err = pingwatch.probe_http("http://127.0.0.1:%d/up" % self.hp, 2)
        self.assertTrue(ok)

    def test_http_503_down(self):
        ok, ms, err = pingwatch.probe_http("http://127.0.0.1:%d/sad" % self.hp, 2)
        self.assertFalse(ok)
        self.assertEqual(err, "HTTP 503")

    def test_http_404_counts_up(self):
        ok, ms, err = pingwatch.probe_http("http://127.0.0.1:%d/missing" % self.hp, 2)
        # 404 is a live server answering
        self.assertTrue(ok)
        self.assertIsNone(err)


class TestStats(unittest.TestCase):
    def test_summarize(self):
        res = [(True, 10.0), (True, 20.0), (False, 0.0), (True, 30.0)]
        st = pingwatch.summarize(res)
        self.assertEqual(st["sent"], 4)
        self.assertEqual(st["recv"], 3)
        self.assertAlmostEqual(st["loss"], 25.0)
        self.assertAlmostEqual(st["avg"], 20.0)
        self.assertEqual(st["min"], 10.0)
        self.assertEqual(st["max"], 30.0)
        self.assertGreater(st["jitter"], 0)

    def test_summarize_all_lost(self):
        st = pingwatch.summarize([(False, 0.0)] * 3)
        self.assertEqual(st["loss"], 100.0)
        self.assertIsNone(st["avg"])

    def test_sparkline(self):
        s = pingwatch.sparkline([(True, 10), (False, 0), (True, 20)], width=3)
        self.assertEqual(len(s), 3)
        self.assertEqual(s[1], "✕")

    def test_percentile_stdev(self):
        self.assertEqual(pingwatch.percentile([5], 95), 5)
        self.assertEqual(pingwatch.percentile([1, 2, 3, 4], 50), 2.5)
        self.assertEqual(pingwatch.stdev([1]), 0.0)
        self.assertAlmostEqual(pingwatch.stdev([2, 4, 4, 4, 5, 5, 7, 9]), 2.138, places=2)


class TestCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tp = tcp_server()
        cls.dp = dead_port()

    def test_ok_exit_zero(self):
        rc = pingwatch.main(["-c", "2", "-i", "0.01", "--no-color",
                             "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 0)

    def test_fail_if_loss(self):
        rc = pingwatch.main(["-c", "2", "-i", "0.01", "--no-color",
                             "--fail-if-loss", "0", "127.0.0.1:%d" % self.dp])
        self.assertEqual(rc, 1)
        rc = pingwatch.main(["-c", "2", "-i", "0.01", "--no-color",
                             "--fail-if-loss", "100", "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 0)

    def test_fail_if_slow(self):
        rc = pingwatch.main(["-c", "2", "-i", "0.01", "--no-color",
                             "--fail-if-slow", "0.0001", "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 1)

    def test_json(self):
        rc = pingwatch.main(["-c", "1", "--json", "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 0)

    def test_bad_target(self):
        self.assertEqual(pingwatch.main([""]), 2)

    def test_render_down(self):
        text = pingwatch.render([("x:1", [(False, 0.0)] * 5)], pingwatch.Palette(True))
        self.assertIn("\x1b[31m", text)
        self.assertIn("DOWN", text)


if __name__ == "__main__":
    unittest.main()
