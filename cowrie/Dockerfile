# Project Cowrie image: the pinned 3.1.5 base plus the CDP per-session deception extension v3 (D-129, D-233).
#
#   sudo -E deploy/build.sh                # runs the extension's trial suites inside the build (docs/OWNER_TASKS.md OT-08)
#   sudo docker compose up -d cowrie
#
# Nothing else changes: same user 999:999, same entrypoint, same volumes (var rw, etc ro), no new published port.
# The control endpoint listens only inside the container on the static control_plane address (see
# cowrie/config/cowrie.cfg [output_cdpcontrol]) and needs the token from .env.
FROM cowrie/cowrie:3.1.5@sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe

ARG CDP_EXTENSION_COMMIT=unknown
ENV CDP_EXTENSION_COMMIT=${CDP_EXTENSION_COMMIT} \
    CDP_BASE_IMAGE_DIGEST=sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe

LABEL org.opencontainers.image.title="autonomous-deception/cowrie" \
      org.opencontainers.image.description="Cowrie 3.1.5 with the CDP per-session deception extension cdp-cowrie-ext-v3" \
      org.opencontainers.image.version="cdp-cowrie-ext-v3" \
      org.opencontainers.image.revision="${CDP_EXTENSION_COMMIT}" \
      org.opencontainers.image.base.digest="sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe"

USER 999:999
COPY --chown=999:999 cowrie/extension/cdpcontrol_core.py cowrie/extension/cdpcontrol_hook.py \
     cowrie/extension/cdpcontrol_http.py cowrie/extension/cdpcontrol.py \
     cowrie/extension/cdpdeception_core.py cowrie/extension/cdpdeception_cowrie.py \
     cowrie/extension/cdpcontrol_trial.py cowrie/extension/cdpcontrol_hook_trial.py \
     cowrie/extension/cdpdeception_trial.py /cowrie/cowrie-git/src/cowrie/output/
# Vetted deception content (decoys, breadcrumbs, templates, placeholders); every file is checked against
# content/manifest.json at plugin start and the modules that need a failing set become unverified.
COPY --chown=999:999 cowrie/extension/content/ /cowrie/cowrie-git/cdp/content/
# Image-level config: read before the mounted etc/cowrie.cfg, which is left untouched (see the file header).
COPY --chown=0:0 cowrie/config/cowrie.cfg /etc/cowrie/cowrie.cfg

# Build-time verification inside the image (a failure fails the build):
#   1. byte-compile the modules;
#   2. cdpcontrol_hook_trial: every pinned Cowrie internal, the egress deny set, the fail-closed wrapper, every egress
#      path variant in every profile, and the real plugin's /health v3;
#   3. cdpcontrol_trial: the endpoint hardening H1-H8, the API and the guard-only routes;
#   4. cdpdeception_trial: every deception module in a real Cowrie shell, telemetry identity, isolation, the
#      monotone world, delay bounds, and no socket opened by any profile (instrumented, with a positive control).
# CDP_REQUIRE_COWRIE=1 turns any "Cowrie not importable" skip into a failure, so nothing passes vacuously.
# Run from the Cowrie working directory so CowrieConfig loads exactly as at runtime.
#
# Step 1 runs as root, and only step 1: the base image byte-compiled /cowrie/cowrie-git/src as root before its own
# USER 999:999 line, so src/cowrie/output/__pycache__ is root:root 0755 and uid 999 cannot add .pyc files to it.
# Compiling as root mirrors that base step; nothing is chowned or made writable, and USER is back to 999:999 for the
# tests and for runtime. The nine modules are named explicitly so the 39 stock output-plugin .pyc files (checked-hash,
# built with SOURCE_DATE_EPOCH) are not rewritten.
USER 0:0
RUN ["/cowrie/cowrie-env/bin/python3", "-m", "compileall", "-q", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_core.py", "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_hook.py", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_http.py", "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol.py", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpdeception_core.py", "/cowrie/cowrie-git/src/cowrie/output/cdpdeception_cowrie.py", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_trial.py", "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_hook_trial.py", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpdeception_trial.py"]
USER 999:999
ENV CDP_REQUIRE_COWRIE=1
RUN ["/cowrie/cowrie-env/bin/python3", "-m", "twisted.trial", "--temp-directory=/tmp/_trial_temp", \
     "cowrie.output.cdpcontrol_hook_trial", "cowrie.output.cdpcontrol_trial", "cowrie.output.cdpdeception_trial"]
ENV CDP_REQUIRE_COWRIE=
