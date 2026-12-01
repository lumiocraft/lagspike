import os
import re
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


class AccentColorTest(unittest.TestCase):
    """The highlight color is amber; blue, purple and cyan ANSI codes are never used."""

    def test_accent_is_amber(self):
        self.assertEqual(pingwatch.Palette(True).accent("x"), "\x1b[1;33mx\x1b[0m")
        self.assertEqual(pingwatch.Palette(False).accent("x"), "x")
        self.assertFalse(hasattr(pingwatch.Palette, "cyan"))

    def test_no_blue_family_codes_in_source(self):
        with open(pingwatch.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIsNone(re.search(r'_(?:w|wrap)\("(?:34|35|36|94|95|96)"', src))


if __name__ == "__main__":
    unittest.main()


class TestResolveErrors(unittest.TestCase):
    """An unresolvable target was never measured: ERROR, not 100% loss."""

    @classmethod
    def setUpClass(cls):
        cls.tp = tcp_server()

    def test_resolve_error_helper(self):
        self.assertIsNone(pingwatch.resolve_error(pingwatch.Target("127.0.0.1:%d" % self.tp)))
        self.assertIsNotNone(pingwatch.resolve_error(pingwatch.Target("nonexistent.invalid")))

    def test_unresolvable_target_exits_2(self):
        rc = pingwatch.main(["-c", "1", "--no-color", "nonexistent.invalid"])
        self.assertEqual(rc, 2)

    def test_error_row_is_not_reported_as_down(self):
        out = pingwatch.render([("nope.invalid:443", [])], pingwatch.Palette(False),
                               {"nope.invalid:443": "gaierror: nope"})
        self.assertIn("ERROR", out)
        self.assertNotIn("DOWN", out)
        self.assertNotIn("100%", out)

    def test_gate_does_not_turn_an_error_into_a_loss_failure(self):
        # would be rc 1 if the errored target counted as 100% loss
        rc = pingwatch.main(["-c", "1", "--no-color", "--fail-if-loss", "0",
                             "nonexistent.invalid"])
        self.assertEqual(rc, 2)

    def test_json_marks_error_targets(self):
        import io
        import json as j
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = pingwatch.main(["-c", "1", "--json", "nonexistent.invalid"])
        self.assertEqual(rc, 2)
        entry = j.loads(buf.getvalue())["targets"]["nonexistent.invalid:443"]
        self.assertIn("error", entry)
        self.assertNotIn("loss", entry)

    def test_mixed_run_still_probes_healthy_targets(self):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = pingwatch.main(["-c", "1", "-i", "0.01", "--no-color",
                                 "127.0.0.1:%d" % self.tp, "nonexistent.invalid"])
        self.assertEqual(rc, 2)  # incomplete run outranks the healthy target
        self.assertIn("OK", buf.getvalue())


class TestCliValidation(unittest.TestCase):
    """Bad arguments and invalid targets exit 2 with a message, never a
    traceback, and never a silent healthy report."""

    @classmethod
    def setUpClass(cls):
        cls.tp = tcp_server()

    def run_cli(self, argv):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                rc = pingwatch.main(argv)
            except SystemExit as exc:  # argparse-level rejection still exits 2
                rc = exc.code
        self.assertNotIn("Traceback", err.getvalue())
        return rc, out.getvalue(), err.getvalue()

    def test_count_zero_probes_nothing_and_fails(self):
        rc, out, err = self.run_cli(["-c", "0", "--no-color", "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 2)
        self.assertIn("--count", err)
        self.assertNotIn("OK", out)  # no false healthy report

    def test_negative_count_fails(self):
        rc, _, _ = self.run_cli(["-c", "-2", "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 2)

    def test_negative_interval_fails(self):
        rc, _, err = self.run_cli(["-c", "1", "-i", "-1", "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 2)
        self.assertIn("--interval", err)

    def test_zero_and_negative_timeout_fail(self):
        for t in ("0", "-0.5"):
            rc, _, err = self.run_cli(["-c", "1", "--timeout", t, "127.0.0.1:%d" % self.tp])
            self.assertEqual(rc, 2)
            self.assertIn("--timeout", err)

    def test_port_zero_is_invalid_not_measured_loss(self):
        rc, out, err = self.run_cli(["-c", "1", "--no-color", "127.0.0.1:0"])
        self.assertEqual(rc, 2)
        self.assertIn("invalid port", err)
        self.assertNotIn("100%", out)

    def test_port_above_65535_is_invalid(self):
        rc, _, err = self.run_cli(["-c", "1", "127.0.0.1:99999"])
        self.assertEqual(rc, 2)
        self.assertIn("invalid port", err)

    def test_http_url_with_bad_port_is_invalid_no_traceback(self):
        rc, _, err = self.run_cli(["-c", "1", "https://127.0.0.1:99999/"])
        self.assertEqual(rc, 2)
        self.assertIn("invalid port", err)

    def test_valid_target_with_bad_args_still_fails(self):
        # mixed: a perfectly good target cannot rescue an invalid invocation
        rc, _, _ = self.run_cli(["-c", "1", "--fail-if-loss", "100",
                                 "127.0.0.1:0"])
        self.assertEqual(rc, 2)

    def test_non_finite_interval_and_timeout_fail(self):
        for opt in ("--interval", "--timeout"):
            for val in ("nan", "inf"):
                rc, _, err = self.run_cli(["-c", "1", opt, val,
                                           "127.0.0.1:%d" % self.tp])
                self.assertEqual(rc, 2, "%s %s" % (opt, val))
                self.assertIn("finite", err)
        # "-inf" never reaches our check: argparse rejects it as an option-like token
        rc, _, _ = self.run_cli(["-c", "1", "--interval", "-inf",
                                 "127.0.0.1:%d" % self.tp])
        self.assertEqual(rc, 2)
