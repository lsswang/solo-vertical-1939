"""零依赖 JSON HTTP 服务（标准库 http.server）。

启动：python -m teaching_chain.cli serve --port 8000

主要接口：
  GET  /health                         健康检查与案件清单
  GET  /api/cases                      案件摘要
  GET  /api/cases/<cid>/owner-view     业主凭案号查询（原因 + 已实付）
  GET  /api/cases/<cid>/audit          审计轨迹
  POST /api/import                     导入案件包 JSON（另一案的复核人/日期/签收）
  POST /api/arbitration/conclusion     仲裁席签发最少披露结论
  POST /api/countersign                提交会签 {case_id, witness_ids, route: direct|A|B}
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .model import CountersignRequest
from .routes import (
    ArbitrationSeat,
    FundCounter,
    run_route_a,
    run_route_b,
)
from .scenarios import build_http_service
from .service import CountersignService, CaseNotFoundError
from .util import as_dt, dumps, jsonable

DEFAULT_WITNESSES = {
    "R": ["W-R-JIA", "W-R-YI"],
    "S": ["W-S-DING", "W-S-WU"],
}
DEFAULT_AT = {
    "R": "2024-04-26T10:00:00",
    "S": "2024-07-10T10:00:00",
}


def create_server(service: CountersignService | None = None,
                  host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    svc = service or build_http_service()

    class Handler(BaseHTTPRequestHandler):
        server_version = "TeachingChainCountersign/1.0"

        def log_message(self, fmt: str, *args: object) -> None:  # 安静
            return

        # -- 基础工具 ------------------------------------------------------
        def _send(self, status: int, payload: object) -> None:
            body = dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        @property
        def svc(self) -> CountersignService:
            return self.server.service  # type: ignore[attr-defined]

        # -- 路由 ----------------------------------------------------------
        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/health":
                self._send(200, {
                    "ok": True,
                    "service": "teaching-chain-countersign",
                    "cases": [
                        {"case_id": c.case_id, "title": c.title,
                         "owner": c.owner_name, "status": c.status.value,
                         "paid_amount": self.svc.ledger.paid_total(c.case_id)}
                        for c in self.svc.cases.values()
                    ],
                })
                return
            parts = [p for p in path.split("/") if p]
            if len(parts) == 2 and parts[0] == "api" and parts[1] == "cases":
                self._send(200, {"cases": [
                    {"case_id": c.case_id, "title": c.title,
                     "owner_name": c.owner_name, "contractor_name": c.contractor_name,
                     "status": c.status.value,
                     "deposit_cap": c.payment_office.deposit_cap,
                     "already_offset": c.payment_office.already_offset,
                     "paid_amount": self.svc.ledger.paid_total(c.case_id)}
                    for c in self.svc.cases.values()]})
                return
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "cases" \
                    and parts[3] == "owner-view":
                self._owner_view(parts[2])
                return
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "cases" \
                    and parts[3] == "audit":
                try:
                    entries = self.svc.audit_trail(parts[2])
                except KeyError:
                    self._send(404, {"error": "CASE_NOT_FOUND", "case_id": parts[2]})
                    return
                self._send(200, {"case_id": parts[2],
                                 "audit": jsonable(entries)})
                return
            self._send(404, {"error": "NOT_FOUND", "path": path})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            try:
                body = self._read_json()
            except json.JSONDecodeError as exc:
                self._send(400, {"error": "BAD_JSON", "detail": str(exc)})
                return

            if path == "/api/import":
                self._handle_import(body)
                return
            if path == "/api/arbitration/conclusion":
                self._handle_conclusion(body)
                return
            if path == "/api/countersign":
                self._handle_countersign(body)
                return
            self._send(404, {"error": "NOT_FOUND", "path": path})

        # -- 处理器 --------------------------------------------------------
        def _owner_view(self, case_id: str) -> None:
            try:
                view = self.svc.owner_view(case_id)
            except CaseNotFoundError:
                self._send(404, {"error": "CASE_NOT_FOUND", "case_id": case_id})
                return
            self._send(200, jsonable(view))

        def _handle_import(self, body: dict) -> None:
            from .importer import import_bundle_dict

            try:
                case = import_bundle_dict(body, self.svc)
            except ValueError as exc:
                self._send(409, {"error": "CASE_EXISTS", "detail": str(exc)})
                return
            except (KeyError, ValueError) as exc:
                self._send(400, {"error": "BAD_BUNDLE", "detail": str(exc)})
                return
            self._send(201, {"ok": True, "case_id": case.case_id,
                              "reviewers": [r.name for r in case.reviewers],
                              "witnesses": [w.witness_id for w in case.witnesses]})

        def _build_request(self, body: dict) -> CountersignRequest:
            case_id = str(body.get("case_id", ""))
            if not case_id:
                raise ValueError("case_id 必填")
            witness_ids = body.get("witness_ids") or DEFAULT_WITNESSES.get(case_id, [])
            at = as_dt(body["submitted_at"]) if body.get("submitted_at") \
                else as_dt(DEFAULT_AT.get(case_id, "2024-04-26T10:00:00"))
            request_id = str(body.get("request_id") or f"HTTP-CS-{case_id}-{len(self.svc.audit) + 1}")
            key = body.get("idempotency_key") or f"HTTP-{case_id}-{request_id}"
            return CountersignRequest(
                request_id=request_id, case_id=case_id,
                witness_ids=list(witness_ids), submitted_at=at,
                idempotency_key=key, actor="HTTP会签端")

        def _handle_conclusion(self, body: dict) -> None:
            case_id = str(body.get("case_id", ""))
            try:
                case = self.svc.get_case(case_id)
            except CaseNotFoundError:
                self._send(404, {"error": "CASE_NOT_FOUND", "case_id": case_id})
                return
            at = as_dt(body["at"]) if body.get("at") else None
            seat = ArbitrationSeat(
                seat_id=str(body.get("seat_id", "ARB-LEGAL-01")),
                on_duty=bool(body.get("seat_on_duty", True)))
            try:
                conc = seat.issue_minimal_conclusion(
                    case, at or self._default_at(case_id))
            except Exception as exc:  # 停办等路由阻断
                self._send(409, {"error": getattr(exc, "code", "SEAT_UNAVAILABLE"),
                                  "message": str(exc)})
                return
            self._send(200, jsonable(conc))

        @staticmethod
        def _default_at(case_id: str):
            from datetime import datetime
            return as_dt(DEFAULT_AT.get(case_id, "2024-04-26T10:00:00"))

        def _handle_countersign(self, body: dict) -> None:
            try:
                req = self._build_request(body)
            except ValueError as exc:
                self._send(400, {"error": "BAD_REQUEST", "detail": str(exc)})
                return
            try:
                self.svc.get_case(req.case_id)
            except CaseNotFoundError:
                self._send(404, {"error": "CASE_NOT_FOUND", "case_id": req.case_id})
                return

            route = str(body.get("route", "direct")).lower()
            if route == "a":
                seat = ArbitrationSeat(on_duty=bool(body.get("seat_on_duty", True)))
                counter = FundCounter(
                    counter_id=str(body.get("counter_id", "CNT-STD-HTTP")),
                    name="HTTP 标准柜",
                    can_view_relationships=bool(body.get("can_view_relationships", False)))
                result = run_route_a(self.svc, req, seat, counter)
                self._send(200, {"route": result.route_name, "errors": result.errors,
                                 "conclusion_id": result.conclusion.conclusion_id
                                 if result.conclusion else None,
                                 "decision": jsonable(result.decision)})
                return
            if route == "b":
                counter = FundCounter(
                    counter_id=str(body.get("counter_id", "CNT-AUDIT-HTTP")),
                    name="HTTP 审计权柜",
                    can_view_relationships=True)
                result = run_route_b(self.svc, req, counter)
                self._send(200, {"route": result.route_name, "errors": result.errors,
                                 "package_id": result.package.package_id
                                 if result.package else None,
                                 "decision": jsonable(result.decision)})
                return

            decision = self.svc.submit_countersign(req)
            self._send(200, {"route": "registry_direct", "decision": jsonable(decision)})

    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.service = svc  # type: ignore[attr-defined]
    return httpd


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    httpd = create_server(host=host, port=port)
    print(f"教学链整改会签服务已启动：http://{host}:{httpd.server_address[1]}")
    print("接口：GET /health | GET /api/cases | GET /api/cases/R/owner-view | "
          "POST /api/countersign")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        httpd.server_close()


def run_in_thread(service: CountersignService | None = None):
    """测试辅助：在后台线程启动 ephemeral 端口服务，返回 (httpd, base_url, thread)。"""
    httpd = create_server(service=service, host="127.0.0.1", port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]
    return httpd, f"http://127.0.0.1:{port}", thread
