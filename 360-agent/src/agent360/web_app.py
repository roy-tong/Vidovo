from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import re
import socket
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import unquote, urlparse, urlsplit

from pydantic import ValidationError

from agent360 import __version__
from agent360.jobs import ArtifactRef, JobManifest, OutputTarget, ResourceBudget
from agent360.runtime import create_job_service, default_runtime_root
from agent360.web_app_routes import (
    DOWNLOAD_TYPES,
    REVIEW_DECISIONS,
    HttpError,
    RangeNotSatisfiable,
    WebAppRoutesMixin,
    _artifact_path,
    _highlight_bytes,
    _index_bytes,
    _is_within,
    _job_workspace,
    _parse_range,
    _redact_remote_paths,
    _safe_filename,
)

LOGGER = logging.getLogger(__name__)

MAX_REQUEST_BYTES = 1_048_576
SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")

HTML_CSP_HEADER = (
    "default-src 'self'; base-uri 'none'; object-src 'none'; "
    "frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; "
    "media-src 'self' blob:; connect-src 'self'; style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'"
)


def _is_loopback_host(host: str) -> bool:
    value = host.strip().strip("[]")
    if not value:
        return False
    try:
        resolved = socket.getaddrinfo(value, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    addresses = []
    for info in resolved:
        address = str(info[4][0]).split("%", 1)[0]
        try:
            parsed = ipaddress.ip_address(address)
        except ValueError:
            return False
        addresses.append(parsed)
    return bool(addresses) and all(address.is_loopback for address in addresses)


def _is_wildcard_host(host: str) -> bool:
    value = host.strip().strip("[]")
    try:
        return ipaddress.ip_address(value).is_unspecified
    except ValueError:
        return False


def _parse_host_header(value: str) -> Optional[Tuple[str, int]]:
    value = value.strip()
    if not value:
        return None
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            return None
        host = value[1:end]
        remainder = value[end + 1 :]
        if remainder:
            if not remainder.startswith(":"):
                return None
            port_text = remainder[1:]
        else:
            port_text = None
    else:
        if value.count(":") > 1:
            return None
        host, separator, port_text = value.partition(":")
        if not separator:
            port_text = None
    if not host:
        return None
    if port_text is None:
        port = 80
    else:
        if not port_text.isdigit():
            return None
        port = int(port_text)
    if not 0 <= port <= 65535:
        return None
    return host, port


def create_server(
    host: str,
    port: int,
    runtime_root: Path,
    service: Any = None,
    allow_remote: bool = False,
    auth_token: Optional[str] = None,
    public_hosts: Optional[list[str]] = None,
) -> ThreadingHTTPServer:
    loopback = _is_loopback_host(host)
    if not loopback and not allow_remote:
        raise ValueError(
            f"refusing to bind non-loopback host {host!r}; "
            "pass allow_remote=True (CLI: --allow-remote) to confirm"
        )
    if allow_remote and not auth_token:
        raise ValueError(
            "allow_remote requires a non-empty auth_token (CLI: --auth-token)"
        )
    if auth_token is not None and not str(auth_token).strip():
        raise ValueError("auth_token must be non-empty")
    owns_service = service is None
    bind_host = host.strip()
    if bind_host.startswith("[") and bind_host.endswith("]"):
        bind_host = bind_host[1:-1]
    normalized_public_hosts = []
    for value in public_hosts or []:
        text_value = str(value).strip()
        if not text_value:
            continue
        parsed_host = _parse_host_header(text_value)
        normalized_public_hosts.append(
            (parsed_host[0] if parsed_host is not None else text_value).casefold()
        )
    if allow_remote and _is_wildcard_host(bind_host) and not normalized_public_hosts:
        raise ValueError(
            "wildcard binding requires public_hosts (CLI: --public-host) allowlist entries"
        )
    if service is None:
        service = create_job_service(Path(runtime_root))
    server_class: type[ThreadingHTTPServer] = ThreadingHTTPServer
    if ":" in bind_host:
        class IPv6ThreadingHTTPServer(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        server_class = IPv6ThreadingHTTPServer
    try:
        server = server_class((bind_host, port), _RequestHandler)
    except Exception:
        if owns_service:
            close = getattr(service, "close", None)
            if callable(close):
                close()
        raise
    server.daemon_threads = True
    server.service = service  # type: ignore[attr-defined]
    server.owns_service = owns_service  # type: ignore[attr-defined]
    server.runtime_root = Path(runtime_root).resolve()  # type: ignore[attr-defined]
    server.bind_host = bind_host  # type: ignore[attr-defined]
    server.loopback = loopback  # type: ignore[attr-defined]
    server.remote = not loopback  # type: ignore[attr-defined]
    server.auth_required = not loopback  # type: ignore[attr-defined]
    server.auth_token = auth_token if not loopback else None  # type: ignore[attr-defined]
    server.public_hosts = set(normalized_public_hosts)  # type: ignore[attr-defined]
    server.public_host_order = list(  # type: ignore[attr-defined]
        dict.fromkeys(normalized_public_hosts)
    )
    server.review_locks = {}  # type: ignore[attr-defined]
    server.review_locks_guard = threading.Lock()  # type: ignore[attr-defined]
    return server


def serve(
    host: str = "127.0.0.1",
    port: int = 8765,
    runtime_root: Optional[Path] = None,
    service: Any = None,
    allow_remote: bool = False,
    auth_token: Optional[str] = None,
    public_hosts: Optional[list[str]] = None,
) -> None:
    server = create_server(
        host,
        port,
        runtime_root or default_runtime_root(),
        service=service,
        allow_remote=allow_remote,
        auth_token=auth_token,
        public_hosts=public_hosts,
    )
    address = server.server_address
    address_host = str(address[0])
    display_host = address_host
    if getattr(server, "remote", False) and _is_wildcard_host(
        str(getattr(server, "bind_host", ""))
    ):
        public_host_order = getattr(server, "public_host_order", [])
        if public_host_order:
            display_host = str(public_host_order[0])
    if ":" in display_host:
        display_host = f"[{display_host}]"
    mode = "remote" if getattr(server, "remote", False) else "local"
    print(
        f"Vidovo {mode} server listening on http://{display_host}:{address[1]}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.server_close()
        finally:
            if getattr(server, "owns_service", False):
                owned_service = getattr(server, "service", None)
                close = getattr(owned_service, "close", None)
                if callable(close):
                    close()


def _validate_segment(value: str) -> str:
    if not SAFE_SEGMENT.fullmatch(value) or value in {".", ".."}:
        raise HttpError(404, "unknown resource")
    return value


ABSOLUTE_PATH_PATTERN = re.compile(
    r"(?<![\w.-])/(?:Users|private|tmp|var|Volumes|home|opt|etc|root|Applications|Library|usr|System|bin|sbin|dev|proc|sys)"
    r"(?:/[^\s\"'<>]*)"
)


def _redact_text(value: str, roots) -> str:
    redacted = value
    for root in sorted({str(root) for root in roots if root}, key=len, reverse=True):
        redacted = redacted.replace(root, "<local-path>")
    return ABSOLUTE_PATH_PATTERN.sub("<local-path>", redacted)


def _redact_strings(value: Any, roots) -> Any:
    if isinstance(value, dict):
        return {
            key: _redact_strings(item, roots)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_strings(item, roots) for item in value]
    if isinstance(value, str):
        return _redact_text(value, roots)
    return value


def _validation_message(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors()
    )


class _RequestHandler(WebAppRoutesMixin, BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "VidovoLocal/1.5"
    timeout = 10

    def log_message(self, format: str, *args: Any) -> None:
        LOGGER.debug("%s - %s", self.address_string(), format % args)

    @property
    def service(self) -> Any:
        return self.server.service  # type: ignore[attr-defined]

    def _redaction_roots(self) -> list[Any]:
        roots = [
            getattr(self.server, "runtime_root", None),
            getattr(self.service, "storage_root", None),
            Path.home(),
        ]
        return [root for root in roots if root]

    def _mark_started(self) -> None:
        self._response_started = True

    def do_GET(self) -> None:
        self._handle("GET")

    def do_HEAD(self) -> None:
        self._handle("HEAD")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, method: str) -> None:
        self._response_started = False
        self._body_consumed = False
        try:
            parsed = urlparse(self.path)
            segments = [unquote(part) for part in parsed.path.split("/") if part]
            self._validate_request(segments)
            self._dispatch(method, segments)
        except HttpError as error:
            if not self._response_started:
                self._send_error(error.status, str(error), error.headers)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            LOGGER.exception("unhandled local web request error")
            if not self._response_started:
                self._send_error(500, "internal server error")

    def _send_error(
        self,
        status: int,
        message: str,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        if self.command == "POST" and not self._body_consumed:
            self.close_connection = True
            self._drain_request_body()
        self._send_json(status, {"error": message}, extra_headers=headers)

    def _drain_request_body(self) -> None:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return
        try:
            remaining = min(max(int(length_header), 0), 65536)
        except ValueError:
            return
        if remaining <= 0:
            return
        try:
            previous_timeout = self.connection.gettimeout()
        except OSError:
            previous_timeout = None
        try:
            self.connection.settimeout(0.5)
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 8192))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.connection.settimeout(previous_timeout)
            except OSError:
                pass

    def _validate_request(self, segments: list[str]) -> None:
        self._validate_host()
        is_api = bool(segments) and segments[0] == "api"
        if not is_api:
            return
        if segments != ["api", "health"]:
            self._validate_auth()
        self._validate_csrf()

    def _validate_host(self) -> None:
        host_header = self.headers.get("Host")
        if not host_header:
            raise HttpError(400, "Host header is required")
        parsed = _parse_host_header(host_header)
        if parsed is None:
            raise HttpError(400, "invalid Host header")
        host, port = parsed
        server_port = int(self.server.server_address[1])  # type: ignore[attr-defined]
        if port != server_port:
            raise HttpError(403, "Host port does not match the bound server")
        if getattr(self.server, "loopback", True):
            if not _is_loopback_host(host):
                raise HttpError(403, "Host is not a loopback address")
            return
        bind_host = str(getattr(self.server, "bind_host", ""))
        if _is_wildcard_host(bind_host):
            allowlist = getattr(self.server, "public_hosts", set())
            if host.casefold() not in allowlist:
                raise HttpError(403, "Host is not in the public-host allowlist")
            return
        if not _is_loopback_host(host) and host.casefold() != bind_host.casefold():
            raise HttpError(403, "Host does not match the bound server")

    def _validate_auth(self) -> None:
        if not getattr(self.server, "auth_required", False):
            return
        expected = getattr(self.server, "auth_token", None)
        provided = None
        authorization = self.headers.get("Authorization")
        if authorization:
            scheme, separator, value = authorization.partition(" ")
            if separator and scheme.casefold() == "bearer":
                provided = value.strip()
        if not provided:
            provided = self.headers.get("X-Vidovo-Token")
        if (
            not provided
            or not expected
            or not hmac.compare_digest(str(provided), str(expected))
        ):
            raise HttpError(
                401,
                "authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )

    def _validate_csrf(self) -> None:
        host_header = self.headers.get("Host", "")
        request_host = _parse_host_header(host_header)
        origin = self.headers.get("Origin")
        if origin is not None:
            parsed = urlsplit(origin)
            origin_host = _parse_host_header(parsed.netloc)
            if (
                parsed.scheme != "http"
                or parsed.path not in {"", "/"}
                or parsed.query
                or parsed.fragment
                or origin_host is None
                or request_host is None
            ):
                raise HttpError(403, "cross-origin request rejected")
            if (
                origin_host[0].casefold() != request_host[0].casefold()
                or origin_host[1] != request_host[1]
            ):
                raise HttpError(403, "cross-origin request rejected")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site is not None and fetch_site.strip().casefold() != "same-origin":
            raise HttpError(403, "cross-site request rejected")

    def _dispatch(self, method: str, segments: list[str]) -> None:
        if method in {"GET", "HEAD"}:
            if not segments:
                self._serve_index()
                return
            if segments == ["highlight"]:
                self._serve_highlight()
                return
            if segments == ["api", "health"]:
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "service": "vidovo",
                        "version": __version__,
                        "modes": ["edit", "discovery"],
                        "loopback": bool(getattr(self.server, "loopback", True)),
                        "remote": bool(getattr(self.server, "remote", False)),
                        "auth_required": bool(
                            getattr(self.server, "auth_required", False)
                        ),
                    },
                )
                return
            if segments == ["api", "workflow-modes"]:
                from agent360.comparison_review import WORKFLOW_MODES

                self._send_json(200, {"modes": WORKFLOW_MODES})
                return
            if segments == ["api", "editing-skills"]:
                self._get_editing_skills()
                return
            if segments[:2] != ["api", "jobs"]:
                raise HttpError(404, "not found")
            if len(segments) == 3:
                self._get_job(segments[2])
                return
            if len(segments) == 4 and segments[3] == "director":
                self._get_director_overview(segments[2])
                return
            if len(segments) == 4 and segments[3] == "candidates":
                self._get_candidates(segments[2])
                return
            if len(segments) == 4 and segments[3] == "versions":
                self._get_versions(segments[2])
                return
            if len(segments) == 4 and segments[3] == "creative":
                self._get_creative_project(segments[2])
                return
            if len(segments) == 4 and segments[3] == "proposals":
                self._get_proposals(segments[2])
                return
            if len(segments) == 4 and segments[3] == "highlight":
                self._get_highlight(segments[2])
                return
            if (
                len(segments) == 7
                and segments[3] == "highlight"
                and segments[4] == "preview-file"
            ):
                self._get_highlight_preview_file(segments[2], segments[5], segments[6])
                return
            if len(segments) == 4 and segments[3] == "review-output":
                self._get_review_output(segments[2])
                return
            if len(segments) == 5 and segments[3] == "artifacts":
                self._get_artifact(segments[2], segments[4])
                return
            if (
                len(segments) == 6
                and segments[3] == "artifacts"
                and segments[5] == "content"
            ):
                self._get_artifact_content(segments[2], segments[4])
                return
            if (
                len(segments) == 6
                and segments[3] == "artifacts"
                and segments[5] == "download"
            ):
                self._download_artifact(segments[2], segments[4])
                return
            raise HttpError(404, "not found")

        if method == "POST":
            if segments == ["api", "jobs"]:
                self._create_job()
                return
            if len(segments) == 4 and segments[:2] == ["api", "jobs"] and segments[3] == "review":
                self._review_job(segments[2])
                return
            if (
                len(segments) == 4
                and segments[:2] == ["api", "jobs"]
                and segments[3] == "review-output"
            ):
                self._review_output(segments[2])
                return
            if (
                len(segments) == 5
                and segments[:2] == ["api", "jobs"]
                and segments[3] == "highlight"
                and segments[4] == "correct"
            ):
                self._correct_highlight(segments[2])
                return
            if (
                len(segments) == 5
                and segments[:2] == ["api", "jobs"]
                and segments[3] == "highlight"
                and segments[4] == "review"
            ):
                self._review_highlight(segments[2])
                return
            if (
                len(segments) == 5
                and segments[:2] == ["api", "jobs"]
                and segments[3] == "highlight"
                and segments[4] == "previews"
            ):
                self._generate_highlight_previews(segments[2])
                return
            if (
                len(segments) == 5
                and segments[:2] == ["api", "jobs"]
                and segments[3] == "highlight"
                and segments[4] == "apply"
            ):
                self._apply_highlight_review(segments[2])
                return
            if len(segments) == 4 and segments[:2] == ["api", "jobs"] and segments[3] == "revise":
                self._revise_job(segments[2])
                return
            if len(segments) == 4 and segments[:2] == ["api", "jobs"] and segments[3] == "freeview":
                self._record_freeview(segments[2])
                return
            if (
                len(segments) == 5
                and segments[:2] == ["api", "jobs"]
                and segments[3] == "versions"
                and segments[4] == "restore"
            ):
                self._restore_version(segments[2])
                return
            if (
                len(segments) == 5
                and segments[:2] == ["api", "jobs"]
                and segments[3] == "proposals"
                and segments[4] == "select"
            ):
                self._select_proposal(segments[2])
                return
            raise HttpError(404, "not found")

        raise HttpError(404, "not found")

    def _read_json(self) -> Dict[str, Any]:
        if self.headers.get_content_type().casefold() != "application/json":
            raise HttpError(415, "Content-Type must be application/json")
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            raise HttpError(411, "Content-Length is required")
        try:
            length = int(length_header)
        except ValueError as error:
            raise HttpError(400, "invalid Content-Length") from error
        if length < 0:
            raise HttpError(400, "invalid Content-Length")
        if length > MAX_REQUEST_BYTES:
            raise HttpError(413, "request body is too large")
        raw = self.rfile.read(length)
        self._body_consumed = True
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise HttpError(400, "request body must be valid JSON") from error
        if not isinstance(payload, dict):
            raise HttpError(400, "request body must be a JSON object")
        return payload

    def _job(self, job_id: str) -> JobManifest:
        _validate_segment(job_id)
        try:
            return self.service.get_job(job_id)
        except KeyError as error:
            raise HttpError(404, f"unknown job: {job_id}") from error

    def _artifact(self, job_id: str, artifact_id: str) -> tuple[JobManifest, ArtifactRef]:
        _validate_segment(artifact_id)
        job = self._job(job_id)
        try:
            return job, self.service.get_artifact(job_id, artifact_id)
        except KeyError as error:
            raise HttpError(404, f"unknown artifact: {artifact_id}") from error

    def _artifact_payload(
        self, job_id: str, artifact: ArtifactRef
    ) -> Dict[str, Any]:
        payload = artifact.model_dump(mode="json", by_alias=True)
        if getattr(self.server, "remote", False):
            payload.pop("uri", None)
            payload["download_url"] = (
                f"/api/jobs/{job_id}/artifacts/{artifact.artifact_id}/download"
            )
            if artifact.kind == "mp4":
                payload["content_url"] = (
                    f"/api/jobs/{job_id}/artifacts/{artifact.artifact_id}/content"
                )
        return payload

    def _job_payload(self, job: JobManifest) -> Dict[str, Any]:
        payload = job.model_dump(mode="json", by_alias=True)
        payload["reviewed"] = job.stage_refs.get("reviewed") == "true"
        if not getattr(self.server, "remote", False):
            return payload
        payload.pop("stage_refs", None)
        payload.pop("receipt_refs", None)
        payload["artifacts"] = [
            self._artifact_payload(job.job_id, artifact)
            for artifact in job.artifacts
        ]
        return payload

    def _create_job(self) -> None:
        payload = self._read_json()
        source_directory = payload.get("source_directory")
        task = payload.get("task")
        if not isinstance(source_directory, str) or not source_directory.strip():
            raise HttpError(400, "source_directory must be a non-empty string")
        if not isinstance(task, str) or not task.strip():
            raise HttpError(400, "task must be a non-empty string")
        mode = payload.get("mode", "edit")
        if mode not in {"edit", "discovery"}:
            raise HttpError(400, "mode must be edit or discovery")

        preferences_payload = payload.get("preferences")
        if preferences_payload is None:
            preferences_payload = {}
        if not isinstance(preferences_payload, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in preferences_payload.items()
        ):
            raise HttpError(400, "preferences must be an object of string values")

        output_payload = payload.get("output")
        if output_payload is None:
            output_payload = {}
        if not isinstance(output_payload, dict):
            raise HttpError(400, "output must be an object")
        budget_payload = payload.get("budget")
        if budget_payload is None:
            budget_payload = {}
        if not isinstance(budget_payload, dict):
            raise HttpError(400, "budget must be an object")
        try:
            output = OutputTarget(**output_payload)
            budget = ResourceBudget(**budget_payload)
        except ValidationError as error:
            raise HttpError(400, _validation_message(error)) from error

        try:
            job = self.service.submit(
                source_directory=source_directory.strip(),
                task=task.strip(),
                preferences=dict(preferences_payload),
                output=output,
                budget=budget,
                mode=mode,
            )
        except ValueError as error:
            raise HttpError(400, str(error)) from error
        self._send_json(
            202,
            self._job_payload(job),
            extra_headers={"Location": f"/api/jobs/{job.job_id}"},
        )

    def _get_job(self, job_id: str) -> None:
        job = self._job(job_id)
        self._send_json(200, self._job_payload(job))

    def _get_artifact(self, job_id: str, artifact_id: str) -> None:
        _job, artifact = self._artifact(job_id, artifact_id)
        self._send_json(200, self._artifact_payload(job_id, artifact))

    def _get_artifact_content(self, job_id: str, artifact_id: str) -> None:
        job, artifact = self._artifact(job_id, artifact_id)
        if artifact.status != "AVAILABLE":
            raise HttpError(409, f"artifact {artifact_id} is not available")
        if artifact.kind != "mp4":
            raise HttpError(409, "only mp4 artifacts can be streamed inline")
        path = _artifact_path(self.service, job_id, job, artifact)
        if path.suffix.lower() != ".mp4":
            raise HttpError(409, "only mp4 artifacts can be streamed inline")
        if not path.is_file():
            raise HttpError(409, f"artifact {artifact_id} file is missing")
        size = path.stat().st_size
        range_header = self.headers.get("Range")
        try:
            requested = _parse_range(range_header, size) if range_header else None
        except RangeNotSatisfiable:
            self._send_json(
                416,
                {"error": "requested range is not satisfiable"},
                extra_headers={"Content-Range": f"bytes */{size}"},
            )
            return
        if requested is None:
            start, end = 0, size - 1
            status = 200
            length = size
        else:
            start, end = requested
            status = 206
            length = end - start + 1

        ascii_name = _safe_filename(path.name, "video.mp4")
        self._mark_started()
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", f'inline; filename="{ascii_name}"')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD" or length == 0:
            return
        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _download_artifact(self, job_id: str, artifact_id: str) -> None:
        job, artifact = self._artifact(job_id, artifact_id)
        if artifact.status != "AVAILABLE":
            raise HttpError(409, f"artifact {artifact_id} is not available")
        path = _artifact_path(self.service, job_id, job, artifact)

        temporary: Optional[Path] = None
        try:
            if path.is_dir():
                temporary = self._zip_directory(path)
                download_path = temporary
                filename = f"{path.name}.zip"
                content_type = "application/zip"
            elif path.is_file():
                download_path = path
                filename = path.name
                content_type = DOWNLOAD_TYPES.get(path.suffix.lower(), "application/octet-stream")
            else:
                raise HttpError(409, f"artifact {artifact_id} file is missing")

            size = download_path.stat().st_size
            ascii_name = _safe_filename(filename, "artifact")
            self._mark_started()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'attachment; filename="{ascii_name}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "sandbox")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                with download_path.open("rb") as handle:
                    while True:
                        chunk = handle.read(64 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _zip_directory(self, directory: Path) -> Path:
        root = directory.resolve()
        handle = tempfile.NamedTemporaryFile(
            prefix="vidovo-project-", suffix=".zip", delete=False
        )
        handle.close()
        archive_path = Path(handle.name)
        try:
            with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
                for child in sorted(root.rglob("*")):
                    if not child.is_file():
                        continue
                    resolved = child.resolve()
                    if not _is_within(resolved, root):
                        continue
                    archive.write(resolved, (Path(directory.name) / resolved.relative_to(root)).as_posix())
        except Exception:
            archive_path.unlink(missing_ok=True)
            raise
        return archive_path

    def _serve_html(self, body: bytes) -> None:
        self._mark_started()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", HTML_CSP_HEADER)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve_highlight(self) -> None:
        self._serve_html(_highlight_bytes())

    def _serve_index(self) -> None:
        self._serve_html(_index_bytes())

    def _get_versions(self, job_id: str) -> None:
        from agent360.task_versions import TaskVersionStore

        job = self._job(job_id)
        store = TaskVersionStore(_job_workspace(self.service, job_id, job))
        self._send_json(200, {"job_id": job_id, "versions": store.list_versions(), "current": store.current()})

    def _get_creative_project(self, job_id: str) -> None:
        from agent360.creative import CreativeProjectStore

        job = self._job(job_id)
        store = CreativeProjectStore(_job_workspace(self.service, job_id, job))
        self._send_json(
            200,
            {"job_id": job_id, "creative_project": store.load().model_dump(mode="json", by_alias=True)},
        )

    def _restore_version(self, job_id: str) -> None:
        from agent360.task_versions import TaskVersionStore

        job = self._job(job_id)
        payload = self._read_json()
        store = TaskVersionStore(_job_workspace(self.service, job_id, job))
        try:
            if payload.get("undo"):
                ver = store.undo()
            elif payload.get("redo"):
                ver = store.redo()
            else:
                ver = store.restore(str(payload.get("version_id") or ""))
        except ValueError as err:
            raise HttpError(400, str(err)) from err
        self._send_json(200, {"job_id": job_id, "restored": ver})

    def _get_proposals(self, job_id: str) -> None:
        from agent360.comparison_review import ProposalComparisonStore

        job = self._job(job_id)
        store = ProposalComparisonStore(_job_workspace(self.service, job_id, job))
        self._send_json(200, {"job_id": job_id, "comparison": store.load()})

    def _select_proposal(self, job_id: str) -> None:
        from agent360.comparison_review import ProposalComparisonStore

        job = self._job(job_id)
        payload = self._read_json()
        store = ProposalComparisonStore(_job_workspace(self.service, job_id, job))
        try:
            updated = store.select_proposal(
                str(payload.get("event_id") or ""),
                str(payload.get("proposal_id") or ""),
                reviewer=str(payload.get("reviewer") or "web_user"),
            )
        except ValueError as err:
            raise HttpError(400, str(err)) from err
        self._send_json(200, {"job_id": job_id, "event": updated})

    def _revise_job(self, job_id: str) -> None:
        from agent360.revision_engine import (
            RevisionConflictError,
            RevisionEvidenceError,
            RevisionLockError,
            RevisionTargetError,
            apply_semantic_revision,
        )
        from agent360.task_versions import TaskVersionStore
        from agent360.v2.contracts import CandidateShotV2

        job = self._job(job_id)
        payload = self._read_json()
        instruction = str(payload.get("instruction") or "").strip()
        if not instruction:
            raise HttpError(400, "instruction must be a non-empty string")
        workspace = _job_workspace(self.service, job_id, job)
        raw_shots = payload.get("candidate_shots")
        pool: list[CandidateShotV2] = []
        if isinstance(raw_shots, list):
            pool = [CandidateShotV2.model_validate(item) for item in raw_shots]
        else:
            cur = TaskVersionStore(workspace).current()
            if cur and isinstance((cur.get("state") or {}).get("shots"), list):
                pool = [CandidateShotV2.model_validate(item) for item in cur["state"]["shots"]]
        lock_requested = bool(payload.get("lock") or payload.get("unlock"))
        if lock_requested:
            from agent360.creative import CreativeLock, CreativeProjectStore
            target_shot_id = str(payload.get("target_shot_id") or "").strip()
            if not target_shot_id:
                raise HttpError(400, "target_shot_id is required for lock operations")
            creative_store = CreativeProjectStore(workspace)
            try:
                if payload.get("unlock"):
                    changed = creative_store.unlock(target_type="shot", target_id=target_shot_id)
                    action = "unlocked" if changed else "lock_not_found"
                else:
                    owner = str(payload.get("lock_owner") or "").strip()
                    if not owner:
                        raise HttpError(400, "lock_owner is required")
                    fields = payload.get("lock_fields") if isinstance(payload.get("lock_fields"), list) else ["*"]
                    creative_store.lock(
                        CreativeLock(target_type="shot", target_id=target_shot_id, fields=fields, owner=owner)
                    )
                    action = "locked"
            except ValueError as err:
                raise HttpError(409, str(err)) from err
            self._send_json(
                200,
                {
                    "job_id": job_id,
                    "action": action,
                    "target_shot_id": target_shot_id,
                    "creative_project_revision": creative_store.load().revision,
                },
            )
            return
        try:
            receipt = apply_semantic_revision(
                workspace=workspace,
                instruction=instruction,
                candidate_pool=pool,
                base_output_config=payload.get("output_config") if isinstance(payload.get("output_config"), dict) else None,
                target_shot_id=str(payload["target_shot_id"]) if payload.get("target_shot_id") else None,
                base_version_id=str(payload["base_version_id"]) if payload.get("base_version_id") else None,
                dry_run=bool(payload.get("dry_run")),
                spatial_evidence=payload.get("spatial_evidence") if isinstance(payload.get("spatial_evidence"), dict) else None,
            )
        except RevisionTargetError as err:
            raise HttpError(400, str(err)) from err
        except RevisionEvidenceError as err:
            raise HttpError(422, str(err)) from err
        except (RevisionConflictError, RevisionLockError) as err:
            raise HttpError(409, str(err)) from err
        receipt["job_id"] = job_id
        self._send_json(200, receipt)

    def _send_json(
        self,
        status: int,
        payload: Dict[str, Any],
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        if getattr(self.server, "remote", False):
            payload = _redact_strings(payload, self._redaction_roots())
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._mark_started()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
