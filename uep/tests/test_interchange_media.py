import hashlib
from pathlib import Path

import pytest

from uep.interchange.errors import MediaRelinkError
from uep.interchange.media import MediaRelinker, apply_relink, build_proxy_map, fingerprint_media
from uep.interchange.model.enums import MediaRelinkStatus
from uep.interchange.model.project import (
    CanonicalProject,
    MediaAsset,
    MediaRepresentation,
    ProjectIdentity,
)


def _project(asset_uri: str, sha: str | None = None, proxy_of: str | None = None) -> CanonicalProject:
    asset = MediaAsset(
        asset_id="asset_1",
        uri=asset_uri,
        sha256=sha,
        media_type="mp4",
        original_paths=[asset_uri],
        proxy_of=proxy_of,
    )
    representation = MediaRepresentation(
        representation_id="representation_1",
        asset_id="asset_1",
        uri=asset_uri,
    )
    return CanonicalProject(
        project_id="project_1",
        name="Media Test",
        source=ProjectIdentity(project_id="project_1", name="Media Test"),
        media_assets=[asset],
        media_representations=[representation],
    )


def _write(path: Path, content: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def test_fingerprint_media_hashes_content(tmp_path):
    path = tmp_path / "clip.mp4"
    digest = _write(path, b"media-bytes")

    fingerprint = fingerprint_media(path)

    assert fingerprint.sha256 == digest
    assert fingerprint.size_bytes == len(b"media-bytes")
    assert fingerprint.quick_hash


def test_relink_exact_absolute_path(tmp_path):
    media = tmp_path / "clip.mp4"
    digest = _write(media, b"media-bytes")
    project = _project(media.as_uri(), digest)

    report = MediaRelinker().relink(project, project_root=tmp_path)

    assert report.status == "PASS"
    assert report.records[0].status == MediaRelinkStatus.EXACT
    assert report.records[0].sha256_match is True


def test_relink_hash_match_in_authorized_search_root(tmp_path):
    original = tmp_path / "missing" / "clip.mp4"
    search = tmp_path / "search"
    digest = _write(search / "renamed.mp4", b"media-bytes")
    project = _project(original.as_uri(), digest)

    report = MediaRelinker([search]).relink(project, project_root=tmp_path)

    assert report.records[0].status == MediaRelinkStatus.HASH_MATCH
    assert report.records[0].method == "content_fingerprint"
    assert report.records[0].resolved_path.endswith("renamed.mp4")


def test_relink_basename_candidate_requires_confirmation(tmp_path):
    original = tmp_path / "missing" / "clip.mp4"
    search = tmp_path / "search"
    _write(search / "clip.mp4", b"different-bytes")
    project = _project(original.as_uri(), "a" * 64)

    report = MediaRelinker([search]).relink(project, project_root=tmp_path)

    assert report.records[0].status == MediaRelinkStatus.CANDIDATE
    assert report.status == "PARTIAL"
    with pytest.raises(MediaRelinkError, match="candidate"):
        apply_relink(project, report)


def test_relink_duplicate_basenames_is_conflict(tmp_path):
    original = tmp_path / "missing" / "clip.mp4"
    search = tmp_path / "search"
    _write(search / "one" / "clip.mp4", b"one")
    _write(search / "two" / "clip.mp4", b"two")
    project = _project(original.as_uri(), "a" * 64)

    report = MediaRelinker([search]).relink(project, project_root=tmp_path)

    assert report.records[0].status == MediaRelinkStatus.CONFLICT
    assert report.status == "FAIL"


def test_relink_missing_media_is_reported(tmp_path):
    project = _project((tmp_path / "missing" / "clip.mp4").as_uri(), "a" * 64)

    report = MediaRelinker().relink(project, project_root=tmp_path)

    assert report.records[0].status == MediaRelinkStatus.MISSING
    assert report.status == "FAIL"


def test_apply_relink_updates_uri_for_exact_match(tmp_path):
    media = tmp_path / "clip.mp4"
    digest = _write(media, b"media-bytes")
    project = _project(media.as_uri(), digest)

    updated = apply_relink(project, MediaRelinker().relink(project, project_root=tmp_path))

    assert updated.media_assets[0].uri == media.as_uri()


def test_proxy_map_maps_original_and_proxy(tmp_path):
    original = tmp_path / "original.mp4"
    proxy = tmp_path / "proxy.mp4"
    _write(original, b"original")
    _write(proxy, b"proxy")
    project = _project(original.as_uri(), proxy_of=None)
    proxy_asset = MediaAsset(
        asset_id="asset_proxy",
        uri=proxy.as_uri(),
        media_type="mp4",
        proxy_of="asset_1",
        original_paths=[proxy.as_uri()],
    )
    project = project.model_copy(update={"media_assets": [*project.media_assets, proxy_asset]})

    mapping = build_proxy_map(project)

    assert mapping.proxy_for(original.as_uri()) == proxy.as_uri()
    assert mapping.original_for(proxy.as_uri()) == original.as_uri()


def test_relink_accepts_one_frame_duration_delta(tmp_path, monkeypatch):
    from uep.interchange.media.fingerprint import MediaFingerprint
    from uep.interchange.model.timebase import Timebase

    search = tmp_path / "search"
    candidate = search / "clip.mp4"
    candidate.parent.mkdir(parents=True)
    candidate.write_bytes(b"candidate")
    missing = (tmp_path / "missing" / "clip.mp4").as_uri()
    asset = MediaAsset(
        asset_id="asset_1",
        uri=missing,
        media_type="mp4",
        duration_ns=14_200_000_000,
        width=1920,
        height=1080,
        frame_rate=Timebase(num=25),
        original_paths=[missing],
    )
    project = CanonicalProject(
        project_id="project_1",
        name="Media Test",
        source=ProjectIdentity(project_id="project_1", name="Media Test"),
        media_assets=[asset],
        media_representations=[],
    )
    fingerprint = MediaFingerprint(
        path=str(candidate),
        sha256="b" * 64,
        quick_hash="b" * 64,
        size_bytes=9,
        duration_ns=14_221_000_000,
        width=1920,
        height=1080,
        frame_rate=Timebase(num=25),
    )
    monkeypatch.setattr(MediaRelinker, "_fingerprint", lambda self, path: fingerprint)

    report = MediaRelinker([search]).relink(project, project_root=tmp_path)

    assert report.records[0].status == MediaRelinkStatus.CANDIDATE
    assert report.records[0].resolved_path == str(candidate.resolve())
