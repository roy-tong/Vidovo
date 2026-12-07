#!/usr/bin/env bash
set -euo pipefail

VERSION="9.0.3"
ARCHIVE_SHA256="ca9648b3add91f598ae8fecdddc18d8e58adc210efff22fd14a3ed39664aa7da"
SOURCE_URL="https://ffmpeg.org/releases/ffmpeg-${VERSION}.tar.xz"
SIGNATURE_URL="${SOURCE_URL}.asc"
FFMPEG_SIGNING_FINGERPRINT="FCF986EA15E6E293A5644F10B4322F04D67658D8"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
THIRD_PARTY_DIR="${ROOT_DIR}/third_party"
SOURCE_PARENT="${THIRD_PARTY_DIR}/ffmpeg-sources"
ARCHIVE="${SOURCE_PARENT}/ffmpeg-${VERSION}.tar.xz"
SIGNATURE="${ARCHIVE}.asc"
SOURCE_DIR="${SOURCE_PARENT}/ffmpeg-${VERSION}"
ARCH="$(uname -m)"
BUILD_DIR="${SOURCE_DIR}"
PREFIX="${THIRD_PARTY_DIR}/ffmpeg/${VERSION}-lgpl-${ARCH}"
DOC_DIR="${PREFIX}/share/doc/ffmpeg"

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "This build script supports macOS only." >&2
    exit 1
fi

for tool in curl shasum tar clang make otool; do
    if ! command -v "${tool}" >/dev/null 2>&1; then
        echo "Required build tool not found: ${tool}" >&2
        exit 1
    fi
done

mkdir -p "${SOURCE_PARENT}"
if [[ ! -f "${ARCHIVE}" ]]; then
    curl --fail --location --retry 3 --output "${ARCHIVE}" "${SOURCE_URL}"
fi
if [[ ! -f "${SIGNATURE}" ]]; then
    curl --fail --location --retry 3 --output "${SIGNATURE}" "${SIGNATURE_URL}"
fi

ACTUAL_ARCHIVE_SHA256="$(shasum -a 256 "${ARCHIVE}" | awk '{print $1}')"
if [[ "${ACTUAL_ARCHIVE_SHA256}" != "${ARCHIVE_SHA256}" ]]; then
    echo "FFmpeg source hash mismatch: expected ${ARCHIVE_SHA256}, got ${ACTUAL_ARCHIVE_SHA256}" >&2
    exit 1
fi
printf '%s  %s\n' "${ARCHIVE_SHA256}" "${ARCHIVE}" > "${ARCHIVE}.sha256"

mkdir -p "${THIRD_PARTY_DIR}/ffmpeg-build"
if command -v gpg >/dev/null 2>&1; then
    SIGNATURE_STATUS="VERIFIED"
    if ! gpg --batch --status-fd 1 --verify "${SIGNATURE}" "${ARCHIVE}" > "${THIRD_PARTY_DIR}/ffmpeg-build/signature-verification.txt" 2>&1; then
        SIGNATURE_STATUS="FAILED"
        echo "Detached signature verification failed; see third_party/ffmpeg-build/signature-verification.txt" >&2
        exit 1
    fi
    if ! awk -v expected="${FFMPEG_SIGNING_FINGERPRINT}" '$1 == "[GNUPG:]" && $2 == "VALIDSIG" && $3 == expected { found = 1 } END { exit !found }' "${THIRD_PARTY_DIR}/ffmpeg-build/signature-verification.txt"; then
        SIGNATURE_STATUS="FAILED_WRONG_SIGNING_KEY"
        echo "Signature is valid but not from the expected FFmpeg release key." >&2
        exit 1
    fi
else
    SIGNATURE_STATUS="NOT_VERIFIED_GPG_UNAVAILABLE"
    printf '%s\n' "${SIGNATURE_STATUS}" > "${THIRD_PARTY_DIR}/ffmpeg-build/signature-verification.txt"
fi

rm -rf "${SOURCE_DIR}" "${PREFIX}"
tar -xJf "${ARCHIVE}" -C "${SOURCE_PARENT}"
mkdir -p "${DOC_DIR}"

CONFIGURE_ARGS=(
    "--prefix=${PREFIX}"
    --disable-gpl
    --disable-nonfree
    --disable-autodetect
    --disable-debug
    --disable-doc
    --disable-ffplay
    --disable-shared
    --enable-static
    --enable-ffmpeg
    --enable-ffprobe
    --enable-pthreads
    --enable-videotoolbox
    --enable-audiotoolbox
    --enable-zlib
)

cd "${BUILD_DIR}"
"${SOURCE_DIR}/configure" "${CONFIGURE_ARGS[@]}"
make -j"${JOBS:-$(sysctl -n hw.ncpu)}"
make install

FFMPEG="${PREFIX}/bin/ffmpeg"
FFPROBE="${PREFIX}/bin/ffprobe"
VERSION_OUTPUT="$("${FFMPEG}" -version 2>&1)"
if [[ "${VERSION_OUTPUT}" == *"--enable-gpl"* || "${VERSION_OUTPUT}" == *"--enable-nonfree"* ]]; then
    echo "Built FFmpeg reports a forbidden GPL/nonfree configure flag." >&2
    exit 1
fi

"${FFMPEG}" -hide_banner -encoders 2>/dev/null | awk '$2 == "h264_videotoolbox" { found = 1 } END { exit !found }'
for decoder in h264 hevc aac png mjpeg; do
    "${FFMPEG}" -hide_banner -decoders 2>/dev/null | awk -v name="${decoder}" '$2 == name { found = 1 } END { exit !found }'
done
for filter in aresample select scale format sine; do
    "${FFMPEG}" -hide_banner -filters 2>/dev/null | awk -v name="${filter}" '$2 == name { found = 1 } END { exit !found }'
done
for muxer in mp4 image2 rawvideo; do
    "${FFMPEG}" -hide_banner -muxers 2>/dev/null | awk -v name="${muxer}" '$2 == name { found = 1 } END { exit !found }'
done
for demuxer in mov image2 rawvideo concat; do
    "${FFMPEG}" -hide_banner -demuxers 2>/dev/null | awk -v name="${demuxer}" '{ count = split($2, names, ","); for (i = 1; i <= count; i++) if (names[i] == name) found = 1 } END { exit !found }'
done

printf '%s\n' "${SOURCE_URL}" > "${DOC_DIR}/source-url.txt"
printf '%s\n' "${ARCHIVE_SHA256}" > "${DOC_DIR}/source-sha256.txt"
printf '%s\n' "${SIGNATURE_STATUS}" > "${DOC_DIR}/signature-status.txt"
printf 'Unmodified official FFmpeg %s source archive and extracted source are retained under third_party/ffmpeg-sources/.\n' "${VERSION}" > "${DOC_DIR}/corresponding-source.txt"
printf './configure' > "${DOC_DIR}/configure-command.txt"
printf ' %q' "${CONFIGURE_ARGS[@]}" >> "${DOC_DIR}/configure-command.txt"
printf '\n' >> "${DOC_DIR}/configure-command.txt"
printf '%s\n' "${VERSION_OUTPUT}" > "${DOC_DIR}/ffmpeg-version.txt"
otool -L "${FFMPEG}" > "${DOC_DIR}/ffmpeg-otool-dependencies.txt"
otool -L "${FFPROBE}" > "${DOC_DIR}/ffprobe-otool-dependencies.txt"
shasum -a 256 "${FFMPEG}" "${FFPROBE}" > "${DOC_DIR}/binary-sha256.txt"
"${FFMPEG}" -hide_banner -encoders 2>/dev/null > "${DOC_DIR}/encoders.txt"
"${FFMPEG}" -hide_banner -decoders 2>/dev/null > "${DOC_DIR}/decoders.txt"
"${FFMPEG}" -hide_banner -filters 2>/dev/null > "${DOC_DIR}/filters.txt"

for notice in LICENSE.md COPYING.LGPLv2.1 COPYING.LGPLv3; do
    if [[ -f "${SOURCE_DIR}/${notice}" ]]; then
        cp "${SOURCE_DIR}/${notice}" "${DOC_DIR}/${notice}"
    fi
done

printf 'FFmpeg: %s\n' "${FFMPEG}"
printf 'FFprobe: %s\n' "${FFPROBE}"
printf 'Source SHA-256: %s\n' "${ARCHIVE_SHA256}"
printf 'Signature: %s\n' "${SIGNATURE_STATUS}"
shasum -a 256 "${FFMPEG}"
