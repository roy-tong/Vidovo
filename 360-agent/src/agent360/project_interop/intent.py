"""Natural-language conversion intent for project interoperability.

This is intentionally conservative: it parses a requested source and target
application and a loss policy, but it never invents a host verification or a
successful conversion.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from pydantic import Field, model_validator

from uep.interchange.model.base import InteropModel
from uep.interchange.translation.loss_policy import LossPolicy

_TARGET_TERMS = {
    "premiere": ("adobe premiere", "premiere pro", "premiere", "prproj", "pr"),
    "resolve": ("davinci resolve", "davinci", "resolve", "达芬奇"),
    "final-cut": ("final cut pro", "final cut", "final-cut", "fcpxml", "fcpx", "fcp"),
    "jianying": ("capcut cn", "jianying", "剪映"),
    "capcut": ("capcut",),
    "insta360": ("insta360", "insprj", "全景"),
    "dji": ("dji studio", "dji mimo", "dji", "mimo", "osmo"),
    "otio": ("opentimelineio", "otioz", "otio"),
    "fcp7-xml": ("fcp7 xml", "fcp7", "xml"),
}

_CONVERT_TERMS = ("转换", "转成", "导出", "convert", "translate", "export", "变成")


class ConversionIntent(InteropModel):
    source_path: Optional[str] = None
    target_application: str
    target_version: Optional[str] = None
    target_format: Optional[str] = None
    loss_policy: LossPolicy = LossPolicy.STRICT
    output_directory: Optional[str] = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    matched_terms: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_target(self) -> "ConversionIntent":
        if not self.target_application:
            raise ValueError("conversion intent requires a target application")
        return self


def _term_pattern(term: str) -> re.Pattern[str]:
    if all(ch.isascii() and (ch.isalnum() or ch in (" ", "-", "_")) for ch in term):
        return re.compile(r"(?<![a-z0-9_])" + re.escape(term) + r"(?![a-z0-9_])", re.IGNORECASE)
    return re.compile(re.escape(term), re.IGNORECASE)


_COMPILED_TERMS = [
    (application, term, _term_pattern(term))
    for application, terms in _TARGET_TERMS.items()
    for term in terms
]


def _match_target(text: str) -> tuple[Optional[str], list[str]]:
    spans: list[tuple[int, int, str]] = []
    for application, _term, pattern in _COMPILED_TERMS:
        for match in pattern.finditer(text):
            spans.append((match.start(), match.end(), application))
    if not spans:
        return None, []
    # Deduplicate overlapping matches by keeping the longest span at each range.
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    filtered: list[tuple[int, int, str]] = []
    for start, end, application in spans:
        if any(s <= start and end <= e for s, e, _ in filtered):
            continue
        filtered.append((start, end, application))
    filtered.sort(key=lambda item: (item[1], item[0]))
    application = filtered[-1][2]
    return application, [app for _, _, app in filtered]


def parse_conversion_intent(
    text: str,
    *,
    source_path: Optional[Path] = None,
    output_directory: Optional[Path] = None,
) -> ConversionIntent:
    target, matches = _match_target(text)
    if target is None:
        raise ValueError("could not identify a target application in the conversion intent")
    if not any(term in text.lower() for term in _CONVERT_TERMS):
        raise ValueError("conversion intent must contain a conversion verb such as convert or 转换")
    loss_policy = LossPolicy.STRICT
    lowered = text.lower()
    if "允许近似" in text or "approximate" in lowered:
        loss_policy = LossPolicy.ALLOW_APPROXIMATE
    if "烘焙" in text or "bake" in lowered:
        loss_policy = LossPolicy.ALLOW_BAKE
    if "允许丢弃" in text or "allow drop" in lowered:
        loss_policy = LossPolicy.ALLOW_DROP
    if "宽松" in text or "permissive" in lowered:
        loss_policy = LossPolicy.PERMISSIVE
    version_match = re.search(r"\b(\d{1,2}\.\d+(?:\.\d+)?)\b", text)
    return ConversionIntent(
        source_path=str(source_path) if source_path else None,
        target_application=target,
        target_version=version_match.group(1) if version_match else None,
        loss_policy=loss_policy,
        output_directory=str(output_directory) if output_directory else None,
        confidence=0.9 if source_path else 0.6,
        matched_terms=matches,
        warnings=[] if source_path else ["no source path was supplied; the caller must provide one"],
    )
