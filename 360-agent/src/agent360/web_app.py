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
from copy import deepcopy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import unquote, urlparse, urlsplit

from pydantic import ValidationError

from agent360 import __version__
from agent360.jobs import ArtifactRef, JobManifest, OutputTarget, ResourceBudget
from agent360.runtime import create_job_service, default_runtime_root

LOGGER = logging.getLogger(__name__)

MAX_REQUEST_BYTES = 1_048_576
REVIEW_DECISIONS = {"SELECTED", "REJECTED", "UNVERIFIED"}
SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")

DOWNLOAD_TYPES = {
    ".mp4": "video/mp4",
    ".json": "application/json; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".otio": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".zip": "application/zip",
    ".csv": "text/csv; charset=utf-8",
}


class HttpError(Exception):
    def __init__(
        self,
        status: int,
        message: str,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


class RangeNotSatisfiable(ValueError):
    pass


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


def _index_bytes() -> bytes:
    return resources.files("agent360").joinpath("static", "index.html").read_bytes()


def _highlight_bytes() -> bytes:
    return resources.files("agent360").joinpath("static", "highlight.html").read_bytes()


def _validate_segment(value: str) -> str:
    if not SAFE_SEGMENT.fullmatch(value) or value in {".", ".."}:
        raise HttpError(404, "unknown resource")
    return value


def _job_workspace(service: Any, job_id: str, job: JobManifest) -> Path:
    configured = job.stage_refs.get("workspace")
    if configured:
        workspace = Path(configured)
    else:
        storage_root = getattr(service, "storage_root", None)
        if storage_root is None:
            raise HttpError(409, "job workspace is not recorded")
        workspace = Path(storage_root) / job_id
    return workspace.resolve()


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def _artifact_path(
    service: Any,
    job_id: str,
    job: JobManifest,
    artifact: ArtifactRef,
) -> Path:
    if not artifact.uri:
        raise HttpError(409, f"artifact {artifact.artifact_id} has no file")
    workspace = _job_workspace(service, job_id, job)
    path = Path(artifact.uri)
    if not path.is_absolute():
        path = workspace / path
    resolved = path.resolve()
    if not _is_within(resolved, workspace):
        raise HttpError(409, "artifact is outside the job workspace")
    return resolved


def _parse_range(header: str, size: int) -> Optional[Tuple[int, int]]:
    if header[: len("bytes=")].lower() != "bytes=":
        raise RangeNotSatisfiable
    spec = header[len("bytes=") :].strip()
    if not spec or "," in spec:
        raise RangeNotSatisfiable
    if spec.startswith("-"):
        suffix_text = spec[1:]
        if not suffix_text.isdigit():
            raise RangeNotSatisfiable
        suffix = int(suffix_text)
        if suffix <= 0 or size <= 0:
            raise RangeNotSatisfiable
        return max(size - suffix, 0), size - 1
    if "-" not in spec:
        raise RangeNotSatisfiable
    start_text, end_text = spec.split("-", 1)
    if not start_text.isdigit():
        raise RangeNotSatisfiable
    start = int(start_text)
    if size <= 0 or start >= size:
        raise RangeNotSatisfiable
    if not end_text:
        return start, size - 1
    if not end_text.isdigit():
        raise RangeNotSatisfiable
    end = int(end_text)
    if end < start:
        raise RangeNotSatisfiable
    return start, min(end, size - 1)


def _safe_filename(name: str, fallback: str) -> str:
    cleaned = name.replace('"', "").replace("\r", "").replace("\n", "")
    return cleaned.encode("ascii", "ignore").decode() or fallback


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


def _redact_remote_paths(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _redact_remote_paths(item)
            for key, item in value.items()
            if key
            not in {
                "uri",
                "project_path",
                "output",
                "receipt_refs",
                "stage_refs",
                "checkpoint",
            }
        }
    if isinstance(value, list):
        return [_redact_remote_paths(item) for item in value]
    return value


def _validation_message(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors()
    )


class _RequestHandler(BaseHTTPRequestHandler):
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
            if segments[:2] != ["api", "jobs"]:
                raise HttpError(404, "not found")
            if len(segments) == 3:
                self._get_job(segments[2])
                return
            if len(segments) == 4 and segments[3] == "candidates":
                self._get_candidates(segments[2])
                return
            if len(segments) == 4 and segments[3] == "highlight":
                self._get_highlight(segments[2])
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
        except RangeNotSatisfiable as error:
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

    def _candidate_pools(self, job_id: str, job: JobManifest) -> list[dict]:
        pools = []
        for artifact in job.artifacts:
            if artifact.kind != "candidate_pool" or artifact.status != "AVAILABLE":
                continue
            path = _artifact_path(self.service, job_id, job, artifact)
            if not path.is_file():
                raise HttpError(409, f"candidate pool {artifact.artifact_id} is missing")
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise HttpError(
                    409, f"candidate pool {artifact.artifact_id} is invalid"
                ) from error
            if not isinstance(payload, dict) or not isinstance(
                payload.get("candidates"), list
            ):
                raise HttpError(409, f"candidate pool {artifact.artifact_id} is invalid")
            pools.append({"artifact_id": artifact.artifact_id, "payload": payload})
        return pools

    def _highlight_plan(
        self, job_id: str, job: JobManifest
    ) -> Optional[tuple[ArtifactRef, Path, dict]]:
        for artifact in job.artifacts:
            if artifact.kind != "highlight_plan" or artifact.status != "AVAILABLE":
                continue
            path = _artifact_path(self.service, job_id, job, artifact)
            if not path.is_file():
                raise HttpError(409, f"highlight plan {artifact.artifact_id} is missing")
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise HttpError(
                    409, f"highlight plan {artifact.artifact_id} is invalid"
                ) from error
            if not isinstance(payload, dict) or not isinstance(payload.get("highlights"), list):
                raise HttpError(409, f"highlight plan {artifact.artifact_id} is invalid")
            return artifact, path, payload
        return None

    def _get_highlight(self, job_id: str) -> None:
        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        artifact, path, payload = found
        review_path = path.with_suffix(path.suffix + ".review.json")
        review = None
        if review_path.is_file():
            try:
                review = json.loads(review_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                review = None
        response = {
            "job_id": job_id,
            "artifact_id": artifact.artifact_id,
            "status": "AVAILABLE",
            "document": payload,
            "review": review,
            "preview_artifacts": [
                {
                    "artifact_id": item.artifact_id,
                    "kind": item.kind,
                    "url": f"/api/jobs/{job_id}/artifacts/{item.artifact_id}/download",
                }
                for item in job.artifacts
                if item.status == "AVAILABLE"
                and item.uri
                and Path(item.uri).suffix.lower() == ".mp4"
            ],
        }
        if getattr(self.server, "remote", False):
            response.pop("review", None)
            response["review_available"] = review is not None
        self._send_json(200, response)

    def _review_highlight(self, job_id: str) -> None:
        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        artifact, path, document = found
        payload = self._read_json()
        decisions = payload.get("decisions")
        if not isinstance(decisions, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in decisions.items()
        ):
            raise HttpError(400, "decisions must be an object of string values")
        normalized = {
            "selected": "selected",
            "rejected": "rejected",
            "SELECTED": "selected",
            "REJECTED": "rejected",
        }
        invalid = sorted(set(decisions.values()) - set(normalized))
        if invalid:
            raise HttpError(400, f"invalid decisions: {', '.join(invalid)}")
        known = {
            str(item.get("highlight_id"))
            for item in document["highlights"]
            if isinstance(item, dict) and item.get("highlight_id")
        }
        unknown = sorted(set(decisions) - known)
        if unknown:
            raise HttpError(400, f"unknown highlights: {', '.join(unknown)}")
        reasons = payload.get("reasons") or {}
        if not isinstance(reasons, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in reasons.items()
        ):
            raise HttpError(400, "reasons must be an object of string values")
        preferred_shots = payload.get("preferred_shots") or {}
        if not isinstance(preferred_shots, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in preferred_shots.items()
        ):
            raise HttpError(400, "preferred_shots must be an object of string values")
        known_shots = {
            str(item.get("shot_id"))
            for item in document.get("shots") or []
            if isinstance(item, dict) and item.get("shot_id")
        }
        unknown_shots = sorted(set(preferred_shots.values()) - known_shots)
        if unknown_shots:
            raise HttpError(400, f"unknown shots: {', '.join(unknown_shots)}")
        reviewer = str(payload.get("reviewer") or "unknown")
        note = str(payload.get("note") or "")
        lock = self._review_lock(f"{job_id}:highlight")
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "highlight review already in progress")
        try:
            updated = deepcopy(document)
            for item in updated["highlights"]:
                if isinstance(item, dict) and item.get("highlight_id") in decisions:
                    item["selection"] = normalized[decisions[str(item["highlight_id"])]]
            state = {
                "schema": "org.ovolab.vidovo.highlight-review/1",
                "document_id": document.get("document_id"),
                "asset_id": document.get("asset_id"),
                "reviewer": reviewer,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "note": note,
                "decisions": [
                    {
                        "highlight_id": highlight_id,
                        "decision": normalized[decision],
                        "reason": reasons.get(highlight_id, ""),
                    }
                    for highlight_id, decision in decisions.items()
                ],
                "preferred_shots": preferred_shots,
            }
            reviewed_path = path.with_suffix(path.suffix + ".reviewed.json")
            review_path = path.with_suffix(path.suffix + ".review.json")
            for target, value in ((reviewed_path, updated), (review_path, state)):
                temp = target.with_name(target.name + ".tmp")
                temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                temp.replace(target)
        finally:
            if lock is not None:
                lock.release()
        response = {
            "status": "REVIEWED",
            "artifact_id": artifact.artifact_id,
            "reviewed_document": str(reviewed_path),
            "review_state": str(review_path),
            "document": updated,
            "review": state,
        }
        if getattr(self.server, "remote", False):
            response.pop("reviewed_document", None)
            response.pop("review_state", None)
        self._send_json(200, response)

    def _correct_highlight(self, job_id: str) -> None:
        from agent360.highlight.corrections import CorrectionError, apply_corrections
        from agent360.highlight.contracts import HighlightDocument

        job = self._job(job_id)
        found = self._highlight_plan(job_id, job)
        if found is None:
            raise HttpError(404, "highlight plan not available")
        artifact, path, document = found
        payload = self._read_json()
        corrections = payload.get("corrections")
        if not isinstance(corrections, list) or not corrections:
            raise HttpError(400, "corrections must be a non-empty list")
        lock = self._review_lock(f"{job_id}:highlight")
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "highlight edit already in progress")
        try:
            try:
                model = HighlightDocument.model_validate(document)
                updated, receipt = apply_corrections(model, corrections)
            except (ValueError, CorrectionError) as error:
                raise HttpError(400, str(error)) from error
            correction_path = path.with_suffix(path.suffix + ".corrections.json")
            temp = correction_path.with_name(correction_path.name + ".tmp")
            temp.write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            temp.replace(correction_path)
            if receipt["status"] == "APPLIED":
                reviewed_path = path.with_suffix(path.suffix + ".reviewed.json")
                temp = reviewed_path.with_name(reviewed_path.name + ".tmp")
                temp.write_text(
                    json.dumps(updated.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                temp.replace(reviewed_path)
        finally:
            if lock is not None:
                lock.release()
        response = {
            "status": "APPLIED" if receipt["status"] == "APPLIED" else "REJECTED",
            "artifact_id": artifact.artifact_id,
            "correction": receipt,
            "document": updated.model_dump(mode="json", by_alias=True),
            "correction_state": str(correction_path),
        }
        if getattr(self.server, "remote", False):
            response.pop("correction_state", None)
        self._send_json(200, response)

    def _get_review_output(self, job_id: str) -> None:
        from agent360.business_api import output_summary

        job = self._job(job_id)
        workspace = _job_workspace(self.service, job_id, job)
        review_path = workspace / "output-review.json"
        user_review = None
        if review_path.is_file():
            try:
                user_review = json.loads(review_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                user_review = None
        payload = output_summary(job)
        payload["user_review"] = user_review
        if getattr(self.server, "remote", False):
            payload.pop("user_review", None)
            payload["user_review_available"] = user_review is not None
        self._send_json(200, payload)

    def _review_output(self, job_id: str) -> None:
        from agent360.business_api import output_summary

        job = self._job(job_id)
        payload = self._read_json()
        decision = str(payload.get("decision") or "").strip().casefold()
        if decision not in {"accepted", "rejected"}:
            raise HttpError(400, "decision must be accepted or rejected")
        reviewer = str(payload.get("reviewer") or "unknown").strip() or "unknown"
        note = str(payload.get("note") or "")
        issues = payload.get("issues") or []
        if not isinstance(issues, list) or not all(isinstance(item, str) for item in issues):
            raise HttpError(400, "issues must be a list of strings")
        lock = self._review_lock(f"{job_id}:output")
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "output review already in progress")
        try:
            workspace = _job_workspace(self.service, job_id, job)
            target = workspace / "output-review.json"
            state = {
                "schema": "org.ovolab.vidovo.output-review/1",
                "job_id": job_id,
                "decision": decision,
                "reviewer": reviewer,
                "note": note,
                "issues": issues,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "user_reported": True,
                "gates": {
                    "editorial": "UNVERIFIED",
                    "host": "UNVERIFIED",
                    "platform": "UNVERIFIED",
                    "user_acceptance": "RECORDED" if decision == "accepted" else "REJECTED",
                },
                "note_scope": "Local user decision only; not L2/L3 business acceptance.",
            }
            temp = target.with_name(target.name + ".tmp")
            temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temp.replace(target)
        finally:
            if lock is not None:
                lock.release()
        response = output_summary(job)
        response["user_review"] = state
        response["status"] = "REVIEWED"
        self._send_json(200, response)

    def _plan_summaries(self, job_id: str, job: JobManifest) -> list[dict]:
        summaries = []
        for artifact in job.artifacts:
            if artifact.kind != "shot_plans" or artifact.status != "AVAILABLE":
                continue
            try:
                path = _artifact_path(self.service, job_id, job, artifact)
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, HttpError):
                continue
            if not isinstance(payload, dict) or not isinstance(
                payload.get("candidates"), list
            ):
                continue
            for item in payload["candidates"]:
                if not isinstance(item, dict):
                    continue
                plan = item.get("plan")
                if not isinstance(plan, dict):
                    continue
                asset_id = plan.get("asset_id") or item.get("asset_id")
                local_candidate_id = (
                    plan.get("local_candidate_id")
                    or plan.get("candidate_id")
                    or item.get("candidate_id")
                )
                review_id = plan.get("review_id") or item.get("review_id")
                if not review_id and asset_id and local_candidate_id:
                    review_id = f"{asset_id}:{local_candidate_id}"
                if not review_id:
                    continue
                summaries.append(
                    {
                        "review_id": review_id,
                        "candidate_id": local_candidate_id,
                        "asset_id": asset_id,
                        "camera_action": plan.get("camera_action"),
                        "selected": bool(item.get("selected")),
                        "recommended": bool(item.get("selected")),
                        "recommendation_reason": item.get("recommendation_reason"),
                        "budget_status": item.get("budget_status"),
                        "exclusion_reason": item.get("exclusion_reason"),
                        "constraint_status": item.get("constraint_status")
                        or plan.get("constraint_status"),
                        "status": plan.get("status"),
                        "score": item.get("score"),
                    }
                )
        return summaries

    def _get_candidates(self, job_id: str) -> None:
        job = self._job(job_id)
        pools = []
        candidates = []
        for pool in self._candidate_pools(job_id, job):
            payload = pool["payload"]
            pool_candidates = payload["candidates"]
            candidates.extend(pool_candidates)
            pools.append(
                {
                    "artifact_id": pool["artifact_id"],
                    "schema": payload.get("schema"),
                    "candidates": pool_candidates,
                    "selected_highlights": payload.get("selected_highlights", []),
                    "selection_status": payload.get("selection_status"),
                }
            )
        self._send_json(
            200,
            {
                "job_id": job_id,
                "pools": pools,
                "candidates": candidates,
                "plan_summaries": self._plan_summaries(job_id, job),
            },
        )

    def _validate_review_decisions(
        self, job_id: str, job: JobManifest, decisions: Dict[str, str]
    ) -> None:
        bare_to_pools: Dict[str, set[str]] = {}
        review_ids = set()
        for pool in self._candidate_pools(job_id, job):
            for candidate in pool["payload"]["candidates"]:
                if not isinstance(candidate, dict):
                    continue
                candidate_id = candidate.get("candidate_id")
                if candidate_id is not None:
                    bare_to_pools.setdefault(str(candidate_id), set()).add(
                        pool["artifact_id"]
                    )
                if candidate.get("review_id"):
                    review_ids.add(str(candidate["review_id"]))
        for decision_key in decisions:
            if decision_key in review_ids:
                continue
            if len(bare_to_pools.get(decision_key, set())) > 1:
                raise HttpError(
                    409,
                    f"ambiguous candidate id {decision_key}; "
                    "use asset_id:candidate_id review_id",
                )

    def _review_lock(self, job_id: str) -> Optional[threading.Lock]:
        guard = getattr(self.server, "review_locks_guard", None)
        locks = getattr(self.server, "review_locks", None)
        if guard is None or locks is None:
            return None
        with guard:
            return locks.setdefault(job_id, threading.Lock())

    def _review_job(self, job_id: str) -> None:
        job = self._job(job_id)
        payload = self._read_json()
        decisions = payload.get("decisions")
        if not isinstance(decisions, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in decisions.items()
        ):
            raise HttpError(400, "decisions must be an object of string values")
        invalid = sorted(set(decisions.values()) - REVIEW_DECISIONS)
        if invalid:
            raise HttpError(
                400,
                f"invalid decisions: {', '.join(invalid)}; "
                "use SELECTED, REJECTED or UNVERIFIED",
            )
        self._validate_review_decisions(job_id, job, decisions)
        lock = self._review_lock(job_id)
        if lock is not None and not lock.acquire(blocking=False):
            raise HttpError(409, "candidate review already in progress")
        try:
            report = self.service.review_candidates(job_id, decisions)
        except ValueError as error:
            raise HttpError(409, str(error)) from error
        finally:
            if lock is not None:
                lock.release()
        if getattr(self.server, "remote", False):
            report = _redact_remote_paths(report)
        self._send_json(200, report)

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

    def _serve_highlight(self) -> None:
        body = _highlight_bytes()
        self._mark_started()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; object-src 'none'; "
            "frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; "
            "media-src 'self' blob:; connect-src 'self'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'",
        )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _serve_index(self) -> None:
        body = _index_bytes()
        self._mark_started()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; object-src 'none'; "
            "frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; "
            "media-src 'self' blob:; connect-src 'self'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'",
        )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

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
