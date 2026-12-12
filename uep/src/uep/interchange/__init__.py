"""Vidovo Project Interoperability Engine.

A six-layer engine for project forensics, codec resolution, native project
adapters, the canonical UEP project model, translation and validation.

The package deliberately depends only on the ``uep`` distribution.  It must
not import ``agent360``; product workflows live in ``agent360.project_interop``.
"""

from uep.interchange.version import INTEROP_SCHEMA_VERSION, INTEROP_VERSION

__all__ = ["INTEROP_SCHEMA_VERSION", "INTEROP_VERSION"]
