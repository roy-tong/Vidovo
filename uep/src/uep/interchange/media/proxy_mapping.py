"""Proxy/original mapping."""

from __future__ import annotations

from typing import Dict, Optional

from pydantic import Field

from uep.interchange.model.base import InteropModel
from uep.interchange.model.project import CanonicalProject


class ProxyMap(InteropModel):
    original_to_proxy: Dict[str, str] = Field(default_factory=dict)
    proxy_to_original: Dict[str, str] = Field(default_factory=dict)

    def proxy_for(self, original_uri: str) -> Optional[str]:
        return self.original_to_proxy.get(original_uri)

    def original_for(self, proxy_uri: str) -> Optional[str]:
        return self.proxy_to_original.get(proxy_uri)


def build_proxy_map(project: CanonicalProject) -> ProxyMap:
    representations = project.representation_by_id()
    assets = project.media_by_id()
    original_to_proxy: Dict[str, str] = {}
    proxy_to_original: Dict[str, str] = {}
    for asset in project.media_assets:
        if not asset.proxy_of:
            continue
        original = assets.get(asset.proxy_of)
        if original is None:
            continue
        original_to_proxy[original.uri] = asset.uri
        proxy_to_original[asset.uri] = original.uri
    for representation in project.media_representations:
        if representation.kind != "proxy":
            continue
        original = assets.get(representation.asset_id)
        if original is None:
            continue
        original_to_proxy.setdefault(original.uri, representation.uri)
        proxy_to_original.setdefault(representation.uri, original.uri)
    return ProxyMap(
        original_to_proxy=original_to_proxy,
        proxy_to_original=proxy_to_original,
    )
