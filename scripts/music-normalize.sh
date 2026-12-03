#!/usr/bin/env bash
# Brings every MP3 in a music folder to the same loudness and the same
# container format, so no track jumps out of the stream. Two-pass EBU R128
# loudnorm (measure, then correct), re-encoded to 48 kHz stereo CBR MP3.
#
#   ./scripts/music-normalize.sh christmas            # in place; originals go to
#                                                     # server/music/backups/christmas
#   ./scripts/music-normalize.sh christmas out/dir    # write to another folder
#
# Knobs (env): TARGET_LUFS (-18), TARGET_TP (-1.5), TARGET_LRA (11),
# BITRATE (320k), SAMPLE_RATE (48000), BACKUP_DIR (server/music/backups/<folder>,
# empty string to keep no originals).
#
# -18 LUFS sits between the quiet 320 kbps masters (-27) and the hot ones
# (-11), so nothing is pushed into clipping: a -27 LUFS track with -12 dBTP
# peaks lands at -3 dBTP. Pick -16 for a louder channel, -20 for a gentler
# one, but use one value for every folder. Re-encoding lossy to lossy costs
# a little; keep BITRATE at 320k so the loss stays inaudible.

set -euo pipefail
cd "$(dirname "$0")/.."

folder="${1:?usage: music-normalize.sh <folder under server/music, or absolute path> [out dir]}"
if [[ "$folder" == /* ]]; then src="$folder"; else src="server/music/${folder}"; fi
dst="${2:-$src}"
TARGET_LUFS="${TARGET_LUFS:--18}"
TARGET_TP="${TARGET_TP:--1.5}"
TARGET_LRA="${TARGET_LRA:-11}"
BITRATE="${BITRATE:-320k}"
SAMPLE_RATE="${SAMPLE_RATE:-48000}"
BACKUP_DIR="${BACKUP_DIR-server/music/backups/$(basename "$folder")}"

[[ -d "$src" ]] || { echo "no such folder: $src" >&2; exit 1; }
mkdir -p "$dst"
[[ -n "$BACKUP_DIR" && "$dst" == "$src" ]] && mkdir -p "$BACKUP_DIR"
command -v ffmpeg >/dev/null || { echo "ffmpeg not found" >&2; exit 1; }

normalize_one() {
  local in="$1" out="$2"
  local tmp="${out}.tmp.mp3" stats
  # Pass 1: measure.
  stats=$(ffmpeg -nostdin -nostats -hide_banner -i "$in" \
    -af "loudnorm=I=${TARGET_LUFS}:TP=${TARGET_TP}:LRA=${TARGET_LRA}:print_format=json" \
    -f null - 2>&1 | sed -n '/^{/,/^}/p')
  local mi mtp mlra mth off
  read -r mi mtp mlra mth off < <(python3 -c '
import json, sys
d = json.loads(sys.argv[1])
print(d["input_i"], d["input_tp"], d["input_lra"], d["input_thresh"], d["target_offset"])' "$stats")
  # Pass 2: correct, linear gain when the measurement allows it, then encode.
  ffmpeg -nostdin -nostats -hide_banner -loglevel error -y -i "$in" \
    -af "loudnorm=I=${TARGET_LUFS}:TP=${TARGET_TP}:LRA=${TARGET_LRA}:measured_I=${mi}:measured_TP=${mtp}:measured_LRA=${mlra}:measured_thresh=${mth}:offset=${off}:linear=true,aresample=${SAMPLE_RATE}" \
    -ar "${SAMPLE_RATE}" -ac 2 -c:a libmp3lame -b:a "${BITRATE}" -map_metadata 0 -id3v2_version 3 \
    "$tmp"
  if [[ "$in" == "$out" && -n "$BACKUP_DIR" ]]; then cp -p "$in" "${BACKUP_DIR}/$(basename "$in")"; fi
  mv -f "$tmp" "$out"
  printf '%-60s %6s LUFS -> %s\n' "$(basename "$in")" "$mi" "$TARGET_LUFS"
}

while IFS= read -r -d '' f; do
  normalize_one "$f" "${dst}/$(basename "$f")"
done < <(find "$src" -maxdepth 1 -type f -iname '*.mp3' -print0 | sort -z)

echo
echo "done: ${dst} normalized to ${TARGET_LUFS} LUFS, ${SAMPLE_RATE} Hz stereo ${BITRATE}."
[[ -n "$BACKUP_DIR" && "$dst" == "$src" ]] && echo "originals kept in ${BACKUP_DIR}"
echo "re-run scripts/music-report.sh to refresh TRACKS.md"
