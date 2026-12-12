import gzip
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import pytest

from uep.interchange.errors import ResourceLimitError
from uep.interchange.forensics import ProjectScanner, scan_project
from uep.interchange.limits import ScanLimits
from uep.interchange.model.enums import ProtectionStatus

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"


def test_gzip_premiere_project_is_detected_as_compressed_xml():
    report = scan_project(FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj")

    assert report.detection.application == "premiere"
    assert report.detection.container == "gzip"
    assert report.detection.format == "xml"
    assert report.detection.version == "33"
    assert report.detection.protection_status == ProtectionStatus.COMPRESSED
    assert report.capabilities.can_decode is True
    assert report.capabilities.can_parse is True
    assert report.inner is not None
    assert report.inner.application == "premiere"


def test_plain_jianying_draft_is_detected_with_json_version():
    report = scan_project(
        FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json"
    )

    assert report.detection.application == "jianying"
    assert report.detection.container == "text"
    assert report.detection.format == "json"
    assert report.detection.version == "360000"
    assert report.detection.protection_status == ProtectionStatus.PLAIN


def test_capcut_draft_is_not_assumed_to_be_jianying():
    report = scan_project(
        FIXTURES / "projects/capcut/5.0/windows/basic_cut/draft_content.json"
    )

    assert report.detection.application == "capcut"


def test_encrypted_openssl_payload_is_blocked_without_bypass():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "secret.project"
        path.write_bytes(b"Salted__" + b"\x00" * 128)
        report = scan_project(path)

    assert report.detection.protection_status == ProtectionStatus.ENCRYPTED_CONFIRMED
    assert report.capabilities.can_parse is False
    assert any("do not bypass" in warning for warning in report.warnings)


def test_high_entropy_unknown_is_not_declared_encrypted():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "unknown.bin"
        path.write_bytes(bytes(range(256)) * 4)
        report = scan_project(path)

    assert report.detection.protection_status in (
        ProtectionStatus.UNKNOWN,
        ProtectionStatus.ENCODED,
    )
    assert report.detection.protection_status != ProtectionStatus.ENCRYPTED_CONFIRMED


def test_zip_path_traversal_is_rejected():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "evil.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("../escape.json", b"{}")

        with pytest.raises(ResourceLimitError, match="escapes"):
            scan_project(path)


def test_zip_containing_draft_detects_inner_application():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "project.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                "draft_content.json",
                json.dumps({"draft_name": "Zipped", "materials": {}, "tracks": []}),
            )
        report = scan_project(path)

    assert report.detection.container == "zip"
    assert report.detection.application == "jianying"
    assert report.detection.protection_status == ProtectionStatus.COMPRESSED
    assert report.archive_entries == ["draft_content.json"]


def test_sqlite_container_is_recognized_without_parsing():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "project.sqlite"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE project (id TEXT)")
        connection.commit()
        connection.close()
        report = scan_project(path)

    assert report.detection.container == "sqlite"
    assert report.detection.format == "sqlite"
    assert report.capabilities.can_inspect is True


def test_directory_scan_fingerprints_each_file():
    report = scan_project(FIXTURES / "projects/jianying/11.4/windows/basic_cut")

    assert report.source.is_directory is True
    assert report.source.sha256
    assert {item.relative_path for item in report.source.files} == {
        "draft_content.json",
        "draft_info.json",
    }
    assert report.detection.application == "jianying"


def test_limits_reject_oversized_file():
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "large.bin"
        path.write_bytes(b"x" * 128)
        scanner = ProjectScanner(ScanLimits(max_file_bytes=16))

        with pytest.raises(ResourceLimitError):
            scanner.scan(path)
