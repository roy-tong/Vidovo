# External gates, human evidence, and license facts

This is a sanitized summary of local preflight receipts. It does not convert file-level tests, source installation, synthetic fixtures, or protocol preparation into external acceptance.

## Agent and NLE preflight

| Gate | Observed fact | Trials / host status | Still required |
|---|---|---|---|
| AGENT-001 | A later authorized run found Codex CLI 0.173.0-alpha.4.1, installed the Skill globally and registered Vidovo MCP. The trusted trial set passed registered-host integration, runtime isolation and filesystem checks for all three tasks. | Natural-language clean first attempts: **9/9** across Discovery (3), fixed Shot Plan render (3) and read-only conflict readback (3). Earlier 0/3 preflight and approval failures remain preserved. | No further AGENT-001 work. NLE host behavior remains a separate NLE-001 Gate. |
| NLE-001 | Adobe Premiere Pro and DaVinci Resolve were not found at the checked conventional `/Applications` and user `Applications` paths. This is not a machine-wide absence claim. | Host verification **UNCHECKED**; every support-matrix operation NOT_RUN. XML/OTIO readback is non-host evidence. | Authorized applications and media on a specified OS/version, with real import/open/edit/save/export/readback and conflict/no-apply checks. |

## Blind shot-planning review

EVAL-003 remains **BLOCKED**. The tracked protocol requires comparable frozen A–E outputs, removal of method/generation identifiers, opaque item IDs, per-content and per-reviewer randomized order, and a private mapping locked before unblinding. Technical defects must be recorded independently before MOS 1–5 and pairwise preference.

Current facts:

- Real Gold, EVAL-002 perception outputs, human best viewpoints, and human reviewers are unavailable.
- Blind package NOT_CREATED; randomization NOT_RUN; private mapping NOT_CREATED.
- Human reviewers: 0. MOS, pairwise outcomes, score distributions, confidence intervals, and reviewer-disagreement results: **none generated**.
- ITU-T P.910 is a methodological reference only for conventional reframed video; no compliance or certification is claimed. ITU-T P.919 is not directly applied because this is not an HMD 360 test.

Local supporting receipts: `uep/benchmark/eval_003_shot_planning_receipt.json` and `artifacts/dataset-validation/shot_blind_review/blind-manifest.json`.

## User research

The [tracked generic protocol](user-research-protocol.md) is frozen for later authorized execution. Current participant_count is **0**; recruitment, consent, baseline, assisted tasks, measurements, and raw-record creation are NOT_RUN/false. No Agent, self-test, developer demonstration, synthetic session, or test provider is participant evidence. No PMF, payment, retention, or market-representativeness conclusion is made.

Local supporting receipts: `artifacts/discovery/user-001/summary-receipt.json` and `artifacts/discovery/user-001/protocol.json`.

## License and release blockers

- The audited FFmpeg 9.0 executable supplied by `imageio-ffmpeg` 0.8.2 has SHA-256 `591260c945d0eef150e3bf82b0ef988bd36a9cecc18ff05d6679617159f0a95e`. Its configure flags include `--enable-gpl` and not `--enable-nonfree`.
- The package metadata license is BSD-2-Clause for `imageio-ffmpeg`; that is not treated as the FFmpeg binary license. Upstream binary build provenance and corresponding FFmpeg source/modifications are UNKNOWN/not identified. Configure flags and `otool` observations are technical evidence, not legal compliance.
- **The local FFmpeg GPL-binary technical issue is resolved by a controlled replacement build.** `tools/ffmpeg/build-macos-lgpl.sh` builds official FFmpeg 9.0.3 with `--disable-gpl --disable-nonfree`, retains the exact hash-verified source archive under ignored `third_party/`, and produced an arm64 binary with SHA-256 `e36f5efd458985c1e9ee37ab595a55a8cc9430c6c29a5e7c7dc9546e5f884b49`. Real VideoToolbox validation and both complete suites passed with `IMAGEIO_FFMPEG_EXE` pointing to this binary. The detached signature is present but **NOT_VERIFIED_GPG_UNAVAILABLE**. Full evidence: `docs/evidence/professional-discovery/ffmpeg-lgpl-build.md`.
- Directly inspected INSV Studio README/LICENSE identify **GPL-3.0-or-later**. The separately inspected `insv` 0.0.4 executable has SHA-256 `8e922bd87f2f823d885cc57b7237f61416fad2f86b25cd5da172e41b721ac21c`; it was not configured into the final clean validation environment and processed no media there.
- User-supplied backend, independent-process integration, and bundled distribution are separate decisions. Process separation alone does not determine GPL obligations. No backend is approved for bundled distribution.
- REL-001/REL-002 remain **BLOCKED / REVIEW_REQUIRED**: PERF-001/PERF-002, INSV/FFmpeg distribution-mode and corresponding-source offer decisions, formal owner/legal decisions, USER-002, and real installer upgrade/rollback remain unresolved. The controlled build does not constitute formal release or legal approval.

Local supporting receipt: `artifacts/discovery/rel_001_release_receipt.json`. No commercial or release approval is claimed.
