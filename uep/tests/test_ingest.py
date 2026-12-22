from uep.ingest import discover_media


def test_source_ingestion_pairs_companions_without_decoding(tmp_path):
    (tmp_path / "CAM_0001.OSV").write_bytes(b"osv")
    (tmp_path / "CAM_0001.LRF").write_bytes(b"lrf")
    (tmp_path / "VID_0001_00_001.insv").write_bytes(b"front")
    (tmp_path / "VID_0001_10_001.insv").write_bytes(b"back")
    (tmp_path / "VID_0001_00_001.insv.pb").write_bytes(b"calibration")
    (tmp_path / "sphere.mp4").write_bytes(b"mp4")

    assets = discover_media(tmp_path)

    assert len(assets) == 3
    dji = next(asset for asset in assets if asset.brand == "dji")
    insta = next(asset for asset in assets if asset.brand == "insta360")
    assert len(dji.source_uris) == 1
    assert dji.companion_uris["proxy"].endswith("CAM_0001.LRF")
    assert len(insta.source_uris) == 2
    assert insta.companion_uris["calibration_pb"].endswith(".insv.pb")
    assert dji.status == "UNCHECKED"


def test_missing_osv_proxy_is_explicit_not_a_decode_failure(tmp_path):
    (tmp_path / "CAM_0002.OSV").write_bytes(b"osv")

    asset = discover_media(tmp_path)[0]

    assert asset.status == "UNCHECKED"
    assert "proxy" in asset.missing_companions
    assert asset.source_uris[0].endswith("CAM_0002.OSV")


def test_registry_inventory_records_photos_and_unpaired_proxies(tmp_path):
    from uep.ingest import write_asset_registry

    (tmp_path / "CAM_0002.OSV").write_bytes(b"osv")
    (tmp_path / "CAM_0002.LRF").write_bytes(b"lrf")
    (tmp_path / "CAM_0003.LRF").write_bytes(b"orphan-proxy")
    (tmp_path / "photo.JPG").write_bytes(b"jpg")

    registry = write_asset_registry(tmp_path)

    import json

    payload = json.loads(registry.read_text(encoding="utf-8"))
    assert payload["inventory"]["photo_count"] == 1
    assert payload["inventory"]["unpaired_proxy_count"] == 1
    assert payload["inventory"]["unpaired_proxies"][0]["path"].endswith("CAM_0003.LRF")
