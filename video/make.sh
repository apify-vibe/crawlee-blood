#!/usr/bin/env bash
# Runs inside the container: simulate, render, encode. Every step skips what is already in /out.
#   make.sh [all]           the whole film
#   make.sh still FRAME...  some frames
set -euo pipefail

film=/opt/bloodshot/target/crawlee_blood
export HOME=/tmp XDG_CACHE_HOME=/tmp/cache TMPDIR=/tmp
export BLOODSHOT_ASSET_CACHE=/out/cache BLOODSHOT_TRACE=cpu
export CRAWLEE_FONTS=/opt/bloodshot/assets CRAWLEE_WAV=/tmp/mix.wav
workers="${RENDER_WORKERS:-4}"
mkdir -p /out/cache /out/frames /out/log
cd /tmp

# Bloodshot prints an xkbcommon warning per process, because the container has no keyboard layouts.
quiet() { grep -v -e '^xkbcommon' -e '^$' || true; }

# These takes come from the liquid solver. One that was cut short starts over. The others, rush,
# hero and pool, are computed frame by frame, so several processes share them.
declare -A solver=([drop]=1 [pour]=1 [fall]=1)

meshes() {
    local take pids=() p
    for take in "$@"; do
        [[ ! -e "/out/cache/$take.done" ]] || continue
        if [[ -n "${solver[$take]:-}" ]]; then
            ( "$film" sim "$take" 2>"/out/log/$take.log" && touch "/out/cache/$take.done" ) & pids+=($!)
        else
            (
                shares=()
                for ((p = 0; p < workers; p++)); do
                    "$film" sim "$take" "$p" "$workers" 2>"/out/log/$take-$p.log" & shares+=($!)
                done
                for s in "${shares[@]}"; do wait "$s"; done
                touch "/out/cache/$take.done"
            ) & pids+=($!)
        fi
    done
    for p in ${pids[@]+"${pids[@]}"}; do
        wait "$p" || { echo "make.sh: a simulation failed" >&2; tail -n 2 /out/log/*.log >&2; exit 1; }
    done
}

# Which take a frame shows. Keep in step with take_at in film.blood.
take_of() {
    local f=$1
    if ((f < 59)); then :; elif ((f < 120)); then echo drop; elif ((f < 212)); then echo pour
    elif ((f < 240)); then echo pool; elif ((f < 300)); then echo rush; elif ((f < 510)); then echo hero; elif ((f < 540)); then echo fall
    else echo pool; fi
}

render() { # render FRAME...: one process, which loads only the meshes of its frames
    local at; at="$(printf 'f%s,' "$@")"
    "$film" --stills /out/frames --at "${at%,}" --json >"/out/log/frames-$1.log" 2>&1 \
        || { echo "make.sh: frames $* failed" >&2; quiet <"/out/log/frames-$1.log" >&2; return 1; }
    echo "frames $1 to ${*: -1}"
}
export -f render quiet; export film

missing() { # print the frames without a picture, a few per line
    local f n=0
    for f in "$@"; do
        [[ -s "/out/frames/f$f.png" ]] && continue
        printf '%s ' "$f"; n=$((n + 1))
        ((n % 10)) || echo
    done
    echo
}

pictures() {
    missing "$@" | sed '/^ *$/d' | xargs -r -P "$workers" -I{} bash -c 'render {}'
    [[ -z "$(missing "$@" | tr -d ' \n')" ]] || { echo "make.sh: frames are missing" >&2; exit 1; }
}

if [[ "${1:-all}" == still ]]; then
    shift
    mapfile -t takes < <(for f in "$@"; do take_of "$f"; done | sort -u)
    meshes ${takes[@]+"${takes[@]}"}
    pictures "$@"
    exit 0
fi

start=$SECONDS
echo "== simulations"
meshes drop pour fall
meshes rush hero pool
echo "== simulations: $((SECONDS - start)) s"

echo "== frames"
mapfile -t all < <(seq 0 599)
pictures "${all[@]}"
echo "== frames: $((SECONDS - start)) s since the start"

echo "== sound and encoding"
"$film" --audio-out /out/mix.wav 2>&1 | quiet
ffmpeg -hide_banner -loglevel error -y -framerate 30 -i /out/frames/f%d.png -i /out/mix.wav \
    -vf "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p" \
    -c:v libx264 -preset slow -crf 17 -color_primaries bt709 -color_trc bt709 -colorspace bt709 \
    -c:a aac -b:a 256k -movflags +faststart -map_metadata -1 -t 20 /out/crawlee-in-blood.mp4

# The film is only done if it decodes from start to end with the expected length and both streams.
frames="$(ffprobe -v error -count_frames -select_streams v:0 -show_entries stream=nb_read_frames -of csv=p=0 /out/crawlee-in-blood.mp4)"
audio="$(ffprobe -v error -select_streams a:0 -show_entries stream=duration -of csv=p=0 /out/crawlee-in-blood.mp4)"
[[ "$frames" == 600 ]] || { echo "make.sh: expected 600 frames, decoded $frames" >&2; exit 1; }
awk -v a="$audio" 'BEGIN { exit !(a > 19.9 && a < 20.1) }' || { echo "make.sh: the sound is $audio s long" >&2; exit 1; }
ffmpeg -hide_banner -nostats -i /out/crawlee-in-blood.mp4 -af ebur128=peak=true -f null - 2>&1 | grep -E '^ +(I|Peak):' || true
echo "OK: 600 frames, $audio s of sound, $((SECONDS - start)) s in total"
