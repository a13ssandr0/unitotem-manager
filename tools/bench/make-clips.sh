#!/bin/bash
# Pre-generated clip set of the performance benchmark: the synthetic FFmpeg `mandelbrot` source (high motion) in
# seven codec, size and rate combinations, 4 s each, played in a loop.
#   tools/bench/make-clips.sh OUTDIR
# Writes OUTDIR/<name>.mp4|webm and OUTDIR/manifest.json: a list of {name, file, codec, width, height, fps, bytes}.
# Every clip is checked with ffprobe against its row. Output is bit-exact for the same FFmpeg build (bitexact flags,
# no metadata). Encoder threads are fixed at 1 and SVT-AV1 runs with lp=1: with more threads the x264 and SVT-AV1 output
# differed between runs (measured); a 2160p encode with 4 threads exceeded the 3 GB cap.
# Run it with `systemd-run --user --collect --wait -q -p MemoryMax=3G -p MemorySwapMax=0 -p RuntimeMaxSec=900`.
set -euo pipefail
OUT=${1:?usage: make-clips.sh OUTDIR}
CLIP_S=4
mkdir -p -- "$OUT"
# name|size|fps|codec|extension|encoder arguments
CLIPS=(
  "h264_720p30|1280x720|30|h264|mp4|-c:v libx264 -preset medium -profile:v high -level 3.1 -b:v 2M -maxrate 2M -bufsize 4M -pix_fmt yuv420p -g 30"
  "h264_1080p30|1920x1080|30|h264|mp4|-c:v libx264 -preset medium -profile:v high -level 4.0 -b:v 4M -maxrate 4M -bufsize 8M -pix_fmt yuv420p -g 30"
  "h264_1080p60|1920x1080|60|h264|mp4|-c:v libx264 -preset medium -profile:v high -level 4.2 -b:v 6M -maxrate 6M -bufsize 12M -pix_fmt yuv420p -g 60"
  "h264_2160p30|3840x2160|30|h264|mp4|-c:v libx264 -preset fast -profile:v high -level 5.1 -b:v 10M -maxrate 10M -bufsize 20M -pix_fmt yuv420p -g 30"
  "hevc_1080p30|1920x1080|30|hevc|mp4|-c:v libx265 -preset fast -b:v 3M -pix_fmt yuv420p -tag:v hvc1 -x265-params log-level=error:keyint=30"
  "vp9_1080p30|1920x1080|30|vp9|webm|-c:v libvpx-vp9 -deadline good -cpu-used 4 -row-mt 1 -b:v 3M -pix_fmt yuv420p -g 30"
  "av1_1080p30|1920x1080|30|av1|mp4|-c:v libsvtav1 -preset 8 -b:v 3M -pix_fmt yuv420p -g 30 -svtav1-params lp=1"
)
ENTRIES=()
for c in "${CLIPS[@]}"; do
  IFS='|' read -r name size fps codec ext args <<<"$c"
  w=${size%x*}; h=${size#*x}
  tmp="$OUT/.$name.partial.$ext"
  final="$OUT/$name.$ext"
  rm -f -- "$tmp"
  # shellcheck disable=SC2086 # $args is a fixed list of encoder options from the table above
  ffmpeg -hide_banner -loglevel error -nostdin -y -f lavfi -i "mandelbrot=size=$size:rate=$fps" \
    -t "$CLIP_S" -threads 1 $args -an -map_metadata -1 -fflags +bitexact -flags:v +bitexact "$tmp"
  mv -f -- "$tmp" "$final"
  ENTRIES+=("$name|$name.$ext|$codec|$w|$h|$fps")
done
# Manifest: bytes measured here, codec and geometry checked with ffprobe (argument lists, no shell).
python3 -I - "$OUT" "${ENTRIES[@]}" <<'PY'
import json, os, subprocess, sys

out = sys.argv[1]
ffprobe_codec = {"h264": "h264", "hevc": "hevc", "vp9": "vp9", "av1": "av1"}
entries = []
for raw in sys.argv[2:]:
    name, fname, codec, width, height, fps = raw.split("|")
    path = os.path.join(out, fname)
    info = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,r_frame_rate", "-of", "json", "--", path],
        check=True, capture_output=True, text=True).stdout
    stream = json.loads(info)["streams"][0]
    if stream["codec_name"] != ffprobe_codec[codec] or int(stream["width"]) != int(width) \
            or int(stream["height"]) != int(height) or stream["r_frame_rate"] != f"{fps}/1":
        sys.exit(f"ffprobe mismatch for {fname}: {stream}")
    entries.append({"name": name, "file": fname, "codec": codec, "width": int(width),
                    "height": int(height), "fps": int(fps), "bytes": os.path.getsize(path)})
manifest = os.path.join(out, "manifest.json")
tmp = manifest + ".partial"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(entries, f, indent=1)
    f.write("\n")
os.replace(tmp, manifest)
with open(manifest, encoding="utf-8") as f:
    check = json.load(f)
if len(check) != len(sys.argv) - 2:
    sys.exit("manifest does not list every clip")
for e in check:
    print(f"{e['file']}: {e['codec']} {e['width']}x{e['height']}@{e['fps']} {e['bytes']} bytes")
print(f"total {sum(e['bytes'] for e in check)} bytes")
PY
ls -la -- "$OUT"
