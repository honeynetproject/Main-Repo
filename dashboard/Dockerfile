# Dashboard image (audit F-03, D-181, D-356): docker compose --profile application build dashboard
# Same pinned Python base as ai-core. Flask and waitress are the only dependencies (exact pins). Runs as non-root, read-only.
FROM python:3.14-slim-bookworm@sha256:3fe1a0b6c2d6b2ebb572906cdabeca75aeb558c0c17db5ffefbcf8094871c32b
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app
WORKDIR /app
COPY dashboard/requirements.txt /app/dashboard/requirements.txt
RUN pip install --no-cache-dir -r /app/dashboard/requirements.txt
COPY dashboard/ /app/dashboard/
# three.js for the 3D charts (D-433): the two build files of the project's npm install (package-lock.json pins
# three@0.187.0); .dockerignore lets only these two files of node_modules/ into the build context, and the app serves them
# only when their SHA-256 matches. Run the install first (it fills node_modules/three).
COPY node_modules/three/build/three.module.js node_modules/three/build/three.core.js /app/vendor/three/
# Sign-in state (D-430): compose mounts the writable ./data/dashboard here; the rest of the container stays read-only.
ENV DASHBOARD_STATE_DIR=/app/state
USER 1000:1000
EXPOSE 8501
# Liveness only: /healthz does not call AI Core, so the dashboard stays "healthy" while AI Core is down and says so itself.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/healthz', timeout=3)"]
CMD ["waitress-serve", "--listen=0.0.0.0:8501", "--call", "dashboard.app:create_app"]
