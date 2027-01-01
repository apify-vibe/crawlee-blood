#!/usr/bin/env bash
# Renders the launch film in a container and writes video/crawlee-in-blood.mp4.
#
#   video/render.sh              simulate, render and encode. Continues where it stopped
#   video/render.sh still 72     only the given frames (0 to 599), as PNG in video/out/<id>/frames
#   video/render.sh image        only build the image and print its ID
#
# CONTAINER_ENGINE=docker|podman picks the engine. Default: the first one that answers.
# RENDER_CPUS=4 and RENDER_MEMORY=6g limit the container.
#
# The image build needs the network. The render has none, sees only video/out and can write only there.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

mode="${1:-all}"
case "$mode" in
    all|image) [[ $# -le 1 ]] || { echo "render.sh: $mode takes no arguments" >&2; exit 2; } ;;
    still)
        [[ $# -ge 2 ]] || { echo "Usage: video/render.sh still FRAME..." >&2; exit 2; }
        for f in "${@:2}"; do
            [[ "$f" =~ ^(0|[1-9][0-9]{0,2})$ ]] && (( f < 600 )) || { echo "render.sh: no frame '$f', use 0 to 599" >&2; exit 2; }
        done ;;
    *) echo "Usage: video/render.sh [all | image | still FRAME...]" >&2; exit 2 ;;
esac

engine="${CONTAINER_ENGINE:-}"
if [[ -z "$engine" ]]; then
    for candidate in podman docker; do
        if "$candidate" info >/dev/null 2>&1; then engine="$candidate"; break; fi
    done
fi
[[ -n "$engine" ]] || { echo "render.sh: neither podman nor docker answers" >&2; exit 69; }

# Everything after the build uses the ID of this very image, never the tag, which another build may
# move. The image holds the compiled film, so its ID also names the folder for frames and meshes.
mkdir -p out
idfile="$(mktemp out/image-id.XXXXXX)"
trap 'rm -f "$idfile"' EXIT
"$engine" build --iidfile "$idfile" -t localhost/crawlee-blood-video -f Containerfile . >&2
image="$(cat "$idfile")"
[[ "$image" =~ ^(sha256:)?[0-9a-f]{64}$ ]] || { echo "render.sh: the build gave no image ID" >&2; exit 1; }
id="${image#sha256:}"; id="${id:0:12}"
echo "image $image"
[[ "$mode" != image ]] || exit 0
mkdir -p "out/$id"

user=(--user "$(id -u):$(id -g)")
[[ "$("$engine" --version)" != podman* ]] || user=(--userns=keep-id)

"$engine" run --rm --init --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges --pids-limit 512 "${user[@]}" \
    --cpus "${RENDER_CPUS:-4}" --memory "${RENDER_MEMORY:-6g}" --memory-swap "${RENDER_MEMORY:-6g}" \
    --tmpfs /tmp:rw,exec,nosuid,nodev,size=1g \
    -v "$PWD/out/$id:/out" "$image" "$@"

if [[ "$mode" == all ]]; then
    cp "out/$id/crawlee-in-blood.mp4" crawlee-in-blood.mp4
    echo "OK: video/crawlee-in-blood.mp4. The frames and meshes in video/out/$id can be deleted."
fi
