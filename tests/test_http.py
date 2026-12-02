"""HTTP JSON 服务的端到端冒烟测试（标准库 urllib + 临时端口）。"""

import json
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from teaching_chain.http_api import create_server, run_in_thread
from teaching_chain.service import CountersignService

FIXTURE_S = Path(__file__).resolve().parent.parent / "fixtures" / "case_s.json"


def request_json(base: str, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{base}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestHttpService(unittest.TestCase):
    def setUp(self):
        self.httpd, self.base, self.thread = run_in_thread()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def test_health_and_cases(self):
        status, body = request_json(self.base, "GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        ids = {c["case_id"] for c in body["cases"]}
        self.assertIn("R", ids)
        self.assertIn("S", ids)

    def test_r_route_b_pay_then_owner_view_and_duplicate(self):
        status, body = request_json(self.base, "POST", "/api/countersign", {
            "case_id": "R", "route": "B",
            "request_id": "HTTP-R-1", "idempotency_key": "HTTP-R-PACK-1"})
        self.assertEqual(status, 200, body)
        decision = body["decision"]
        self.assertEqual(decision["status"], "released")
        self.assertEqual(decision["payable_amount"], 7)

        # 同幂等键重放 -> duplicate，不二次付款
        status, body2 = request_json(self.base, "POST", "/api/countersign", {
            "case_id": "R", "route": "B",
            "request_id": "HTTP-R-1", "idempotency_key": "HTTP-R-PACK-1"})
        self.assertEqual(status, 200)
        self.assertTrue(body2["decision"]["duplicate"])

        status, view = request_json(self.base, "GET", "/api/cases/R/owner-view")
        self.assertEqual(status, 200)
        self.assertEqual(view["paid_amount"], 7)
        self.assertEqual(len(view["payments"]), 1)
        raw = json.dumps(view, ensure_ascii=False)
        self.assertNotIn("SEC-OTHER-R-44X", raw)

    def test_owner_view_unknown_case_404(self):
        status, body = request_json(self.base, "GET", "/api/cases/NOPE/owner-view")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "CASE_NOT_FOUND")

    def test_import_bundle_and_pay_s(self):
        # 用全新空服务启动一个 server
        httpd, base, thread = run_in_thread(CountersignService())
        try:
            bundle = json.loads(FIXTURE_S.read_text(encoding="utf-8"))
            status, body = request_json(base, "POST", "/api/import", bundle)
            self.assertEqual(status, 201, body)
            self.assertEqual(body["case_id"], "S")

            status, body = request_json(base, "POST", "/api/countersign", {
                "case_id": "S", "route": "B",
                "request_id": "HTTP-S-1", "idempotency_key": "HTTP-S-PACK-1"})
            self.assertEqual(status, 200, body)
            self.assertEqual(body["decision"]["status"], "released")
            self.assertEqual(body["decision"]["payable_amount"], 4)

            status, view = request_json(base, "GET", "/api/cases/S/owner-view")
            self.assertEqual(status, 200)
            self.assertEqual(view["paid_amount"], 4)
            raw = json.dumps(view, ensure_ascii=False)
            self.assertNotIn("SEC-OTHER-S-7Q", raw)
            self.assertNotIn("P-OTHER-7", raw)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=2)

    def test_arbitration_conclusion_endpoint(self):
        status, body = request_json(self.base, "POST",
                                    "/api/arbitration/conclusion",
                                    {"case_id": "R"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["case_id"], "R")
        self.assertEqual(body["binding_token"], "REL-R-3")
        self.assertIn("seal", body)
        self.assertNotIn("employer", json.dumps(body))


if __name__ == "__main__":
    unittest.main()
