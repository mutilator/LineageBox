#!/usr/bin/env bash
# bash .github/start_image.sh <image>: starts a LineageBox image as installs do, before it is published. The tests run
# on the source, so a file the Dockerfile leaves out, or a package missing from docker/requirements.txt, shows only
# here. Needs Docker, and nothing else: the containers get no network, and what they write goes with them.
set -euo pipefail
export MSYS_NO_PATHCONV=1   # Git Bash on Windows would rewrite /data
image=$1
name="lineagebox-start-$$"
trap 'code=$?; [ $code = 0 ] || docker logs --tail 40 "$name" 2>&1 || true; docker rm -f "$name" >/dev/null 2>&1 || true; exit $code' EXIT

echo "== its packages have all they ask for (desktop OpenCV is left out: docker/requirements.in) and load"
missing="$(docker run --rm --network none --entrypoint /venv/bin/pip "$image" check | grep -v 'opencv-python,' || true)"
case "$missing" in "" | "No broken requirements"*) ;; *) echo "$missing"; exit 1 ;; esac
docker run --rm --network none --entrypoint python "$image" -c \
  "import cv2, insightface.app, onnxruntime, pillow_heif, pypdfium2, rawpy, sklearn.cluster, webauthn"
docker run --rm --network none "$image" --help >/dev/null

# answers <path> <text>: the page there, asked for inside the container, holds the text. Waits up to a minute for it.
answers() {
  docker exec -i "$name" python - "$1" "$2" <<'PY'
import sys, time, urllib.request
path, text = sys.argv[1:]
for _ in range(60):
    try:
        said = urllib.request.urlopen(f"http://127.0.0.1:8000{path}", timeout=10).read().decode()
        break
    except OSError as e:
        said = f"no answer: {e}"
        time.sleep(1)
if text not in said:
    sys.exit(f"{path} doesn't have {text!r}: {said[:500]}")
PY
}

echo "== the setup wizard, as docker run shows it"
docker run -d --name "$name" --network none "$image" >/dev/null
answers / "LineageBox"
docker exec "$name" python -m lineagebox.health
docker rm -f "$name" >/dev/null

echo "== the web app and a worker pass on a new catalog, as compose runs them: an ordinary user with no root powers"
docker run -d --name "$name" --network none --user 1000:1000 --cap-drop ALL --security-opt no-new-privileges \
  -e LINEAGEBOX_SETUP=done --tmpfs /data:uid=1000,gid=1000 --tmpfs /photos/local:uid=1000,gid=1000 "$image" >/dev/null
answers / "LineageBox"
answers /static/app.js "X-Requested-With"
docker exec "$name" python -m lineagebox.health
docker exec "$name" python -m lineagebox worker --once
[ "$(docker inspect -f '{{.State.Running}}' "$name")" = true ]
echo "== $image starts"
