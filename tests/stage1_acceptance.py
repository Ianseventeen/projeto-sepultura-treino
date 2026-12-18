"""Black-box acceptance tests for stage 1 (shared counter). Stdlib only.

Usage: BASE_URL=http://127.0.0.1:8080 python tests/stage1_acceptance.py
test_ac2_fresh_start_value_is_zero only passes on a freshly started service
and runs first (alphabetical name 'test_a...' sorts before others via ordering below).
"""
import http.client
import json
import os
import threading
import time
import unittest
from urllib.parse import urlparse

BASE = urlparse(os.environ.get("BASE_URL", "http://127.0.0.1:8080"))


def call(method, path, body=None, raw=None, headers=None, timeout=15):
    conn = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=timeout)
    try:
        data = raw if raw is not None else (None if body is None else json.dumps(body))
        h = dict(headers or {})
        if data is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/json"
        t = time.monotonic()
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        payload = r.read()
        return r.status, r.getheader("Content-Type"), payload, time.monotonic() - t
    finally:
        conn.close()


def jcall(method, path, **kw):
    s, ct, p, dt = call(method, path, **kw)
    return s, ct, json.loads(p), dt


def reset(n):
    s, _, p, dt = call("POST", "/_test/reset", body={"value": n})
    assert s == 204 and p == b"", (s, p)
    return dt


def read():
    s, _, b, _ = jcall("GET", "/counter")
    assert s == 200
    return b["value"]


def is_json(ct):
    return ct is not None and ct.split(";")[0].strip().lower() == "application/json"


class Acceptance(unittest.TestCase):
    def setUp(self):
        if self._testMethodName != "test_ac2_fresh_start_value_is_zero":
            reset(0)

    def test_ac2_fresh_start_value_is_zero(self):
        # Valid only on a freshly started service; this is the first test run.
        s, ct, b, _ = jcall("GET", "/counter")
        self.assertEqual(s, 200)
        self.assertTrue(is_json(ct))
        self.assertEqual(b, {"value": 0})

    def test_ac2_repeated_reads_same(self):
        reset(5)
        for _ in range(5):
            self.assertEqual(jcall("GET", "/counter")[2], {"value": 5})

    def test_ac1_health(self):
        reset(3)
        s, ct, p, _ = call("GET", "/health")
        self.assertEqual(s, 200)
        self.assertTrue(is_json(ct), ct)
        self.assertEqual(json.loads(p), {"status": "ok"})
        for _ in range(3):
            call("GET", "/health")
        self.assertEqual(read(), 3)

    def test_ac3_increment(self):
        reset(10)
        s, ct, b, _ = jcall("POST", "/counter/increment")
        self.assertEqual((s, b), (200, {"value": 11}))
        self.assertTrue(is_json(ct))
        self.assertEqual(read(), 11)

    def test_ac4_empty_and_object_body(self):
        reset(0)
        self.assertEqual(jcall("POST", "/counter/increment")[2], {"value": 1})
        self.assertEqual(jcall("POST", "/counter/increment", body={})[2], {"value": 2})
        self.assertEqual(jcall("POST", "/counter/increment", raw="")[2], {"value": 3})
        self.assertEqual(jcall("POST", "/counter/increment", raw="{}",
                               headers={"Content-Type": "text/plain"})[2], {"value": 4})
        self.assertEqual(read(), 4)

    def test_ac4_every_request_increments(self):
        for i in range(1, 21):
            self.assertEqual(jcall("POST", "/counter/increment", body={})[2], {"value": i})

    def test_ac5_reset(self):
        s, ct, p, dt = call("POST", "/_test/reset", body={"value": 7})
        self.assertEqual((s, p), (204, b""))
        self.assertLess(dt, 10)
        self.assertEqual(read(), 7)

    def test_ac5_repeated_resets_no_residue(self):
        for n in (500, 0, 1000000, 7, 0, 42):
            jcall("POST", "/counter/increment")
            jcall("POST", "/counter/increment")
            reset(n)
            self.assertEqual(read(), n)
            self.assertEqual(jcall("POST", "/counter/increment")[2], {"value": n + 1})

    def test_ac6_shared_and_sequence(self):
        reset(7)
        self.assertEqual(jcall("POST", "/counter/increment")[2], {"value": 8})
        self.assertEqual(jcall("POST", "/counter/increment")[2], {"value": 9})
        self.assertEqual(read(), 9)

    def test_ac6_keepalive_connection_shares_state(self):
        reset(0)
        c1 = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=15)
        c2 = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=15)
        try:
            for conn, exp in ((c1, 1), (c2, 2), (c1, 3)):
                conn.request("POST", "/counter/increment", body="{}",
                             headers={"Content-Type": "application/json"})
                r = conn.getresponse()
                self.assertEqual(json.loads(r.read()), {"value": exp})
            c2.request("GET", "/counter")
            self.assertEqual(json.loads(c2.getresponse().read()), {"value": 3})
        finally:
            c1.close()
            c2.close()

    def _run(self, fns):
        out = [None] * len(fns)
        barrier = threading.Barrier(len(fns))

        def w(i):
            barrier.wait()
            try:
                out[i] = fns[i]()
            except Exception as e:  # recorded and asserted by caller
                out[i] = e
        ts = [threading.Thread(target=w, args=(i,)) for i in range(len(fns))]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        return out

    def test_ac7_concurrent_increments_exact(self):
        base, n = 100, 50
        reset(base)
        res = self._run([lambda: call("POST", "/counter/increment", body={}) for _ in range(n)])
        for r in res:
            self.assertNotIsInstance(r, Exception)
            self.assertEqual(r[0], 200)
        vals = sorted(json.loads(r[2])["value"] for r in res)
        self.assertEqual(vals, list(range(base + 1, base + n + 1)))
        self.assertEqual(read(), base + n)
        for r in res:
            self.assertLess(r[3], 5)

    def test_ac7_concurrent_increments_larger(self):
        reset(0)
        res = self._run([lambda: call("POST", "/counter/increment") for _ in range(200)])
        vals = sorted(json.loads(r[2])["value"] for r in res)
        self.assertEqual(vals, list(range(1, 201)))
        self.assertEqual(read(), 200)

    def test_ac7_concurrent_resets_and_increments(self):
        reset(0)
        fns = [lambda: call("POST", "/counter/increment") for _ in range(40)]
        fns += [lambda: call("POST", "/_test/reset", body={"value": 1000}) for _ in range(5)]
        res = self._run(fns)
        for r in res:
            self.assertNotIsInstance(r, Exception)
        for r in res[:40]:
            self.assertEqual(r[0], 200)
            self.assertIsInstance(json.loads(r[2])["value"], int)
        for r in res[40:]:
            self.assertEqual((r[0], r[2]), (204, b""))
        # Linearizable: final value is 1000 + (increments after last reset), within bounds.
        v = read()
        self.assertGreaterEqual(v, 0)
        self.assertLessEqual(v, 1040)
        # Service is still consistent afterward.
        reset(5)
        self.assertEqual(jcall("POST", "/counter/increment")[2], {"value": 6})

    def test_ac9_latency(self):
        worst = 0
        for m, p in (("GET", "/health"), ("GET", "/counter"), ("POST", "/counter/increment")):
            worst = max(worst, call(m, p)[3])
        self.assertLess(worst, 5)
        self.assertLess(reset(1), 10)

    def test_ac11_formats(self):
        for m, p in (("GET", "/health"), ("GET", "/counter"), ("POST", "/counter/increment")):
            s, ct, body, _ = call(m, p)
            self.assertEqual(s, 200)
            self.assertTrue(is_json(ct), (p, ct))
            self.assertIsInstance(json.loads(body), dict)
        s, ct, body, _ = call("POST", "/_test/reset", body={"value": 0})
        self.assertEqual((s, body), (204, b""))


if __name__ == "__main__":
    # Run the fresh-start check first.
    loader = unittest.TestLoader()
    loader.sortTestMethodsUsing = lambda a, b: (a != "test_ac2_fresh_start_value_is_zero", a) > (b != "test_ac2_fresh_start_value_is_zero", b) and 1 or -1
    unittest.main(testLoader=loader, verbosity=2)
