# LineageBox's image: the web UI, the worker and the 720p copies service all run from it (linux/amd64 and linux/arm64).
# The base is named by its digest as well, so that .github/dependabot.yml can propose the next one when Docker has
# rebuilt it with Debian's fixes (both lines here, and whisper_service/Dockerfile's).
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
COPY docker/requirements.txt /tmp/requirements.txt
# every package is in requirements.txt, so nothing else is let in (--no-deps): not desktop OpenCV, which insightface asks
# for and which needs X11 libraries (docker/requirements.in)
RUN python -m venv /venv \
 && /venv/bin/pip install --no-cache-dir --disable-pip-version-check --no-deps --require-hashes --only-binary :all: \
      -r /tmp/requirements.txt

FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
# ffmpeg for videos: probing, frames, sound for transcripts and 720p copies (Debian's build, with x264);
# tzdata so TZ can name a zone (TZ=Europe/Berlin); ExifTool to write rotations into photo files (writeback.py);
# DejaVu Sans (which ffmpeg brings in anyway) for the words on tours saved as a video, accents and all (slideshow.py).
# packages.txt lists every Debian package in the image with its version (THIRD_PARTY_NOTICES.md says why)
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ffmpeg tzdata libimage-exiftool-perl \
    fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /app \
 && dpkg-query -W > /app/packages.txt
COPY --from=build /venv /venv
COPY lineagebox /app/lineagebox
COPY docker/config.toml /app/docker/config.toml
# LineageBox's license, and what else the image includes and under which licenses
COPY LICENSE THIRD_PARTY_NOTICES.md /app/
COPY docker/licenses /app/licenses
# compiled now, so containers running as any user (PUID/PGID) never need to write next to the code;
# python-packages.txt: the exact Python packages, whose license files are in /venv/lib/python3.12/site-packages
RUN /venv/bin/python -m compileall -q /app/lineagebox \
 && /venv/bin/pip freeze --all --disable-pip-version-check > /app/python-packages.txt
ENV PATH=/venv/bin:$PATH PYTHONPATH=/app PYTHONUNBUFFERED=1 LINEAGEBOX_CONFIG=/app/docker/config.toml
# onnxruntime (the face models run on it) reports the machine it runs on to Microsoft unless this is set
ENV ORT_DISABLE_TELEMETRY=1
# serve starts the setup wizard instead of LineageBox until a compose file says LINEAGEBOX_SETUP: done, as the wizard's
# and compose.manual.yaml do, while no catalog folder is mounted (lineagebox/setup/__init__.py: first_start)
ENV LINEAGEBOX_SETUP=wizard
# where this image's releases are published (owner/name on GitHub), for Status → Version and updates; a fork's CI
# sets its own
ARG LINEAGEBOX_REPOSITORY="mutilator/LineageBox"
ENV LINEAGEBOX_UPDATES_REPOSITORY=$LINEAGEBOX_REPOSITORY
WORKDIR /app
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=20s --start-period=120s --retries=3 CMD ["python", "-m", "lineagebox.health"]
# org.opencontainers.image.source comes from docker/metadata-action in CI
LABEL org.opencontainers.image.title="LineageBox" \
      org.opencontainers.image.licenses="AGPL-3.0-only" \
      org.opencontainers.image.description="A private family archive: the family tree, and the photos and videos its people are in"
ENTRYPOINT ["python", "-m", "lineagebox"]
# the web UI, or, before LineageBox is set up, its setup wizard: what `docker run -p 8000:8000 <image>` shows
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
