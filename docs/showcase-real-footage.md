# Vidovo Real-Footage & NLE Interoperability Showcase (v1.12.1)

**Date:** 2026-12-13  
**Scope:** Reproducible summary of real 360° camera footage runs, multi-NLE project interoperability tests, and the live macOS CapCut 9.9.0 round-trip run recorded in [`docs/interop-real-sample-report.md`](interop-real-sample-report.md) and `docs/evidence/professional-discovery/`.  
**Media redistribution notice:** Third-party camera raw files remain strictly local (`samples/` is gitignored) to respect publisher redistribution terms. This showcase publishes verifiable metrics, command shapes, and receipts without redistributing third-party footage.

<p align="center">
  <img src="../assets/launch/vidovo-interop-benchmark.svg" alt="Vidovo v1.12.1 Real-Footage and NLE Interop Benchmark" width="840">
</p>

## 1. Live Desktop Host Verification: macOS CapCut 9.9.0 (7/7 PASS)

Scope: the live host run used a 24-frame, ~1-second minimal project. It does not generalise to complex native projects; those remain `UNCHECKED`.

Generated a native CapCut draft from UEP, registered it in CapCut 9.9.0 (`darwin`), opened it with zero media-relink modal after fixing native `file://` path serialization (`_native_media_path()` in `jianying.py`), saved, relaunched, read back, and exported a real 1080p `.mov`.

| Stage | Result | Observed Evidence (2026-12-12) |
| --- | --- | --- |
| `import` | **PASS** | Registered in `root_meta_info.json`, recognized on CapCut 9.9.0 home screen without relink error |
| `open` | **PASS** | Opened `Vidovo_Live_Verify` in CapCut editor (`1415×923`) with zero relink dialog |
| `save` | **PASS** | Persisted 14 timeline files + updated `draft_info.json` / `draft_meta_info.json`; readback `ANALYZED` |
| `reopen` | **PASS** | Relaunched CapCut 9.9.0 and reopened project cleanly (`locked=True`, no relink modal) |
| `export` | **PASS** | Exported real 1080p 24-frame `.mov` (`1,067,708 bytes`) via CapCut Export |
| `visual` | **PASS** | Reference vs live export: **min SSIM `0.99912`**, **mean PSNR `42.716 dB`**, **MAE `1.096`**, `0` black frames |
| `audio` | **PASS** | Reference vs live export: **correlation `0.99632`**, **offset `0.0000s`**, **duration delta `0.0015s`** |

## 2. Long-Form 5.7K 360° Deep-Seek Benchmark (11.1 Minutes / 2.57 GB)

Tested planar E1 reprojection seeking deep into a real 11.1-minute (`667.3s`, `2,576.3 MB`) 5.7K 360° night-market recording (`t = 600.0s` with `250ms` handles) across two NLE export targets:

| Target | Wall Time | Status | Structural / Semantic / Media | Visual & Audio Cross-Run Parity |
| --- | ---: | --- | --- | --- |
| Premiere FCP7 XML | `11.02s` | `DELIVERED` | `PASS` / `PASS` / `PASS` | `SSIM 1.00000` · `PSNR 100.0` · `MAE 0.000` |
| CapCut Native Draft | `11.84s` | `DELIVERED` | `PASS` / `PASS` / `PASS` | Audio `correlation 1.00000` · `offset 0.0000s` |

## 3. Real Raw 360° Camera Footage & Multi-NLE Matrix

- **Real dual-fisheye camera raw corpus (64 files, 4.29 GB, SHA-256 verified)**:
  - **Insta360 X5** (`580 MB .insv`) → Premiere FCP7 XML: stitched via `insv-studio`, baked to planar MP4, `DELIVERED` (`struct=PASS, sem=PASS, media=PASS, E1=PASS`).
  - **DJI Osmo 360** (`375 MB .OSV`) → CapCut native draft: stitched via `OpenOSV`, baked to planar MP4, `DELIVERED` (`struct=PASS, sem=PASS, media=PASS, E1=PASS`).
  - **DJI Osmo 360 II** (10-bit `.osv`): full decode + stitch + planar reframe `PASS`.
- **Real NLE projects (17 projects, 128 conversion attempts, 0 crashes)**. Every conversion used `--allow-approximate --allow-bake`; zero crashes is execution stability, not lossless conversion:
  - **DaVinci Resolve 20.3.1 `.drp`** (`113 KB`, 11 tracks / 73 clips / 13 assets, 60fps): converts to Premiere FCP7 XML and Resolve OTIO with `struct=PASS, sem=PASS`.
  - **Avid / OTIO `.aaf`** (6 real files): all 6 analyze cleanly; `30fps.aaf` and `avid_data_track_example.aaf` pass `struct=PASS, sem=PASS` across all 5 targets (Premiere, Final Cut, Resolve, Jianying, CapCut).
  - **Encrypted Jianying 9.0.0 & 11.9.3 drafts**: detected as `protection=ENCODED` and honestly reported as `BLOCKED` with zero decryption or bypass attempts.

## 4. Try It Locally in 30 Seconds (Zero Upload)

```bash
pip install vidovo==1.12.1
vidovo version
vidovo doctor

# Inspect any local NLE project or 360° directory
uep project adapters
uep project matrix
uep project inspect /path/to/your_project.prproj
```

## 5. Honest Open Boundaries

- Live desktop host verification for **Premiere Pro**, **DaVinci Resolve**, **Final Cut Pro**, and **DJI Studio** remains `UNCHECKED` until those hosts run on a licensed desktop machine.
- 1-hour continuous footage stress benchmarks, GPU comparison runs, and dual-reviewer human Gold Set / MOS editorial scoring remain open.
- Detailed conversion report: [`docs/interop-real-sample-report.md`](interop-real-sample-report.md) · Open gates: [`docs/vidovo-external-blockers.md`](vidovo-external-blockers.md).
