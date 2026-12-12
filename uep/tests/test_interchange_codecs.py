import gzip
import json
import zipfile
from pathlib import Path

import pytest

from uep.interchange.codecs import (
    Authorization,
    AuthorizedCodecPlugin,
    AuthorizedLocalCodecProvider,
    CodecContext,
    CompressionCodecProvider,
    HostBridge,
    HostBridgeProvider,
    OfficialSdkProvider,
    PlainCodecProvider,
    SourceData,
    default_codec_registry,
)
from uep.interchange.errors import CodecBlocked, CodecUnavailable

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures/interchange"


def _source(path: Path) -> SourceData:
    return SourceData.from_path(path)


def test_gzip_premiere_payload_decodes_to_xml():
    source = _source(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"
    )
    payload = CompressionCodecProvider().decode(source, CodecContext())

    assert payload.provider == "compression"
    assert payload.container == "gzip"
    assert payload.data.lstrip().startswith(b"<?xml")
    assert b"PremiereData" in payload.data


def test_plain_json_provider_reads_draft():
    source = _source(
        FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json"
    )
    payload = PlainCodecProvider().decode(source, CodecContext())

    assert payload.media_type == "application/json"
    assert json.loads(payload.data)["draft_name"] == "Basic Cut"


def test_zip_provider_returns_entries():
    with __import__("tempfile").TemporaryDirectory() as directory:
        path = Path(directory) / "project.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("draft_content.json", json.dumps({"materials": {}, "tracks": []}))
            archive.writestr("meta/info.json", "{}")
        payload = CompressionCodecProvider().decode(_source(path), CodecContext())

    assert payload.container == "zip"
    assert {entry.name for entry in payload.entries} == {
        "draft_content.json",
        "meta/info.json",
    }
    assert any(entry.data for entry in payload.entries)


def test_registry_selects_compression_for_prproj():
    source = _source(
        FIXTURES / "projects/premiere/26.3/windows/basic_cut/basic_cut.prproj"
    )
    payload = default_codec_registry().decode(source)

    assert payload.provider == "compression"


def test_registry_pinned_provider_fails_when_it_cannot_decode():
    source = _source(
        FIXTURES / "projects/jianying/11.4/windows/basic_cut/draft_content.json"
    )
    context = CodecContext(options={"provider": "compression"})

    with pytest.raises(CodecUnavailable, match="pinned"):
        default_codec_registry().decode(source, context)


class _FakeCodec(AuthorizedCodecPlugin):
    name = "test-local"
    application = "jianying"
    versions = ["11.4"]
    platforms = ["macOS"]

    def probe(self, source, context):
        return source.filename.endswith(".draft")

    def decode(self, source, context):
        return b'{"draft_name": "Decoded", "materials": {}, "tracks": []}'

    def encode(self, data, context):
        return b"encoded:" + data


def test_authorized_codec_requires_matching_authorization():
    provider = AuthorizedLocalCodecProvider([_FakeCodec()])
    with __import__("tempfile").TemporaryDirectory() as directory:
        path = Path(directory) / "sample.draft"
        path.write_bytes(b"opaque")

        source = _source(path)
        with pytest.raises(CodecBlocked):
            provider.decode(source, CodecContext())

        payload = provider.decode(
            source,
            CodecContext(
                authorization=Authorization(provider="test-local", granted=True, subject="tester")
            ),
        )
        assert payload.provider == "test-local"
        assert b"Decoded" in payload.data


class _FakeBridge(HostBridge):
    application = "premiere"
    display_name = "Fake Premiere"

    def probe(self, context):
        return True

    def import_project(self, source, context):
        return b"<PremiereData/>"

    def export_project(self, data, context):
        return b"exported:" + data


def test_host_bridge_roundtrips_bytes():
    provider = HostBridgeProvider([_FakeBridge()])
    with __import__("tempfile").TemporaryDirectory() as directory:
        path = Path(directory) / "sample.prproj"
        path.write_bytes(b"opaque")
        source = _source(path)
        payload = provider.decode(source, CodecContext(application_hint="premiere"))
        assert payload.data == b"<PremiereData/>"
        assert provider.encode(payload, CodecContext(application_hint="premiere")) == b"exported:<PremiereData/>"


def test_official_sdk_reports_unavailable_without_registered_decoder():
    provider = OfficialSdkProvider()
    with __import__("tempfile").TemporaryDirectory() as directory:
        path = Path(directory) / "sample.drp"
        path.write_bytes(b"opaque")
        source = _source(path)
        with pytest.raises(CodecUnavailable):
            provider.decode(source, CodecContext(application_hint="resolve"))


def test_compression_encode_zip_and_gzip():
    provider = CompressionCodecProvider()
    with __import__("tempfile").TemporaryDirectory() as directory:
        path = Path(directory) / "sample.json"
        path.write_bytes(b'{"a": 1}')
        payload = PlainCodecProvider().decode(_source(path), CodecContext())

        gzip_bytes = provider.encode(payload, CodecContext(options={"container": "gzip"}))
        assert gzip.decompress(gzip_bytes) == b'{"a": 1}'
        zip_bytes = provider.encode(payload, CodecContext(options={"container": "zip"}))
        with zipfile.ZipFile(__import__("io").BytesIO(zip_bytes)) as archive:
            assert archive.read("sample.json") == b'{"a": 1}'
