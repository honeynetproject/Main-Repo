# Dashboard image (audit F-03, D-181): docker compose --profile application build dashboard
# Same pinned Python base as ai-core. Streamlit is the only dependency (exact pin). Runs as non-root, read-only.
FROM python:3.14-slim-bookworm@sha256:3fe1a0b6c2d6b2ebb572906cdabeca75aeb558c0c17db5ffefbcf8094871c32b
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_HEADLESS=true STREAMLIT_SERVER_ENABLE_CORS=true STREAMLIT_SERVER_ENABLE_XSRF_PROTECTION=true
WORKDIR /app
COPY dashboard/requirements.txt /app/dashboard/requirements.txt
RUN pip install --no-cache-dir -r /app/dashboard/requirements.txt
COPY dashboard/ /app/dashboard/
USER 1000:1000
EXPOSE 8501
CMD ["streamlit", "run", "/app/dashboard/app.py", "--server.address=0.0.0.0", "--server.port=8501"]
