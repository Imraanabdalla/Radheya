# syntax=docker/dockerfile:1
#
# The web version of the assistant, for a browser or phone:   docker compose up -d --build
#
# A container can't see a Windows desktop, a microphone or loudspeakers. So the browser does the listening and
# speaking here, and the tools that control a PC are left out. For those, run the desktop app (run_windows.bat).

FROM python:3.12-slim AS build
WORKDIR /build
COPY requirements-server.txt requirements-server.lock ./
RUN python -m venv /venv \
 && /venv/bin/pip install --no-cache-dir --disable-pip-version-check -r requirements-server.txt -c requirements-server.lock \
 && /venv/bin/pip uninstall --yes pip

FROM python:3.12-slim
LABEL org.opencontainers.image.title="Radheya (web version)"
ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    RADHEYA_HOST=0.0.0.0 \
    RADHEYA_PORT=8080 \
    RADHEYA_DATA_DIR=/data
RUN useradd --uid 10001 --user-group --no-create-home --home-dir /data --shell /usr/sbin/nologin app \
 && install --directory --owner=app --group=app --mode=0700 /data
WORKDIR /app
COPY --from=build /venv /venv
# .dockerignore lists the files that may go into the image; your .env and data never do.
COPY . .
RUN python -m compileall -q /app
USER app
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request as u; u.urlopen(f\"http://127.0.0.1:{os.environ['RADHEYA_PORT']}/healthz\", timeout=4)"]
CMD ["python", "main.py", "--serve"]
