from __future__ import annotations

import json
import re
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .app import WindDispatchApplication
from .forecast_intake import IntakeFailure


SUBMIT_PATH = re.compile(r"^/api/dispatch/([^/]+)/submit$")
INSTRUCTION_PATH = re.compile(r"^/api/instructions/([^/]+)$")
VERSION_PATH = re.compile(r"^/api/versions/([^/]+)/activate$")


def routes() -> list[dict[str, str]]:
    return [
        {"method": "GET", "path": "/healthz", "purpose": "health"},
        {"method": "GET", "path": "/routes", "purpose": "route catalog"},
        {"method": "GET", "path": "/api/state", "purpose": "grid commitment state"},
        {"method": "GET", "path": "/api/versions", "purpose": "list rule generations"},
        {"method": "POST", "path": "/api/versions", "purpose": "register rule version"},
        {"method": "POST", "path": "/api/versions/{id}/activate", "purpose": "activate or roll back"},
        {"method": "POST", "path": "/api/dispatch/plan", "purpose": "merge shards and create plan"},
        {"method": "POST", "path": "/api/dispatch/{id}/submit", "purpose": "submit idempotent grid instruction"},
        {"method": "GET", "path": "/api/instructions/{id}", "purpose": "read dispatch receipt"},
    ]


def make_handler(application: WindDispatchApplication) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "WindMerge/1.0"

        def log_message(self, format: str, *args: object) -> None:
            return

        def send_json(self, status: int, payload: Any) -> None:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def read_json(self) -> dict[str, Any]:
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError as exc:
                raise ValueError("invalid Content-Length") from exc
            if size < 1 or size > 2_000_000:
                raise ValueError("JSON body required")
            payload = json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("JSON object required")
            return payload

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/healthz":
                    self.send_json(HTTPStatus.OK, {"status": "ok"})
                    return
                if parsed.path == "/routes":
                    self.send_json(HTTPStatus.OK, {"routes": routes()})
                    return
                if parsed.path == "/api/versions":
                    self.send_json(
                        HTTPStatus.OK, {"versions": application.versions()}
                    )
                    return
                if parsed.path == "/api/state":
                    window = parse_qs(parsed.query).get("window_id", [""])[0]
                    self.send_json(HTTPStatus.OK, application.state(window))
                    return
                match = INSTRUCTION_PATH.match(parsed.path)
                if match:
                    self.send_json(
                        HTTPStatus.OK, application.instruction(match.group(1))
                    )
                    return
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            except KeyError:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            except IntakeFailure as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                body = self.read_json()
                if parsed.path == "/api/versions":
                    version = str(body.get("version", ""))
                    record = application.ledger.register_version(
                        version,
                        Decimal(str(body.get("correction_factor", "1"))),
                        body.get("parent"),
                        activate=bool(body.get("activate", True)),
                    )
                    self.send_json(
                        HTTPStatus.CREATED,
                        {
                            "version": record.version,
                            "correction_factor": record.correction_factor,
                            "active": record.active,
                        },
                    )
                    return
                version_match = VERSION_PATH.match(parsed.path)
                if version_match:
                    record = application.ledger.activate(version_match.group(1))
                    self.send_json(
                        HTTPStatus.OK,
                        {"active_version": record.version},
                    )
                    return
                if parsed.path == "/api/dispatch/plan":
                    expected_raw = body.get("expected_intervals", {})
                    expected = {
                        str(site): tuple(str(value) for value in values)
                        for site, values in expected_raw.items()
                    }
                    rows = body.get("rows")
                    if not isinstance(rows, list):
                        raise ValueError("rows must be a list")
                    result = application.prepare(
                        rows,
                        str(body.get("window_id", "")),
                        str(body.get("generation", "")),
                        str(body.get("strategy", "scoped")),
                        Decimal(str(body.get("baseline_mw", "0"))),
                        expected,
                        tuple(body.get("applied_sites", [])),
                        Decimal(str(body.get("reserve_floor_mw", "0"))),
                    )
                    self.send_json(HTTPStatus.CREATED, result)
                    return
                submit_match = SUBMIT_PATH.match(parsed.path)
                if submit_match:
                    self.send_json(
                        HTTPStatus.OK,
                        application.submit(submit_match.group(1)),
                    )
                    return
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            except KeyError:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            except IntakeFailure as exc:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self.send_json(HTTPStatus.CONFLICT, {"error": str(exc)})

    return Handler


def build_server(
    application: WindDispatchApplication,
    host: str = "127.0.0.1",
    port: int = 24420,
) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(application))


def serve(application: WindDispatchApplication, host: str, port: int) -> None:
    server = build_server(application, host, port)
    print(json.dumps({"listening": f"http://{host}:{port}", "routes": routes()}))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
