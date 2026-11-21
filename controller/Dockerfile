# Controller image (audit F-03, D-179): docker compose --profile application build controller
# Also runs the Safety Guard as the separate `safety-guard` service (D-175: same image, its own container, its own
# command and token). Standard library only: the controller imports ai_core.rl/observations (never the classifier),
# the guard imports only ai_core's follower and persistence.
FROM python:3.14-slim-bookworm@sha256:3fe1a0b6c2d6b2ebb572906cdabeca75aeb558c0c17db5ffefbcf8094871c32b

LABEL org.opencontainers.image.title="autonomous-deception controller" \
      org.opencontainers.image.description="RL controller service and Safety Guard (standard library)"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STATE_DIR=/app/state
WORKDIR /app
COPY ai_core/ /app/ai_core/
COPY controller/ /app/controller/
COPY safety_guard/ /app/safety_guard/
COPY deploy/safety/ /app/deploy/safety/
# Phase 13 v2 (D-224): the permitted-action policy the controller service loads (CONTROLLER_POLICY_PATH).
COPY deploy/policy/permitted_actions.json /app/deploy/policy/permitted_actions.json
USER 1000:1000
EXPOSE 9000 9100
CMD ["python", "-m", "controller.service"]
