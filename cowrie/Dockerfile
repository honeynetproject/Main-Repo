# Project Cowrie image: the pinned 3.1.5 base plus the CDP per-session extension (D-129).
#
#   docker compose build cowrie            # runs the extension's hardening tests inside the build
#   docker compose up -d cowrie            # after the control_plane network change (one announced restart)
#
# Nothing else changes: same user 999:999, same entrypoint, same volumes (var rw, etc ro), no new
# published port. The control endpoint listens only inside the container on the static control_plane
# address (see cowrie/config/cowrie.cfg [output_cdpcontrol]) and needs the token from .env.
FROM cowrie/cowrie:3.1.5@sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe

ARG CDP_EXTENSION_COMMIT=unknown
ENV CDP_EXTENSION_COMMIT=${CDP_EXTENSION_COMMIT} \
    CDP_BASE_IMAGE_DIGEST=sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe

LABEL org.opencontainers.image.title="autonomous-deception/cowrie" \
      org.opencontainers.image.description="Cowrie 3.1.5 with the CDP per-session deception adapter cdp-cowrie-ext-v1" \
      org.opencontainers.image.version="cdp-cowrie-ext-v1" \
      org.opencontainers.image.revision="${CDP_EXTENSION_COMMIT}" \
      org.opencontainers.image.base.digest="sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe"

USER 999:999
COPY --chown=999:999 cowrie/extension/cdpcontrol_core.py cowrie/extension/cdpcontrol_hook.py \
     cowrie/extension/cdpcontrol_http.py cowrie/extension/cdpcontrol.py \
     cowrie/extension/cdpcontrol_trial.py cowrie/extension/cdpcontrol_hook_trial.py /cowrie/cowrie-git/src/cowrie/output/
COPY --chown=999:999 cowrie/extension/templates/profile_g/ /cowrie/cowrie-git/cdp/templates/profile_g/
# Image-level config: read before the mounted etc/cowrie.cfg, which is left untouched (see the file header).
COPY --chown=0:0 cowrie/config/cowrie.cfg /etc/cowrie/cowrie.cfg

# Build-time verification inside the image (a failure fails the build):
#   1. byte-compile the modules;
#   2. the hook tests against the real Cowrie 3.1.5 class: the pinned getCommand hash, the computed
#      15-name egress deny set and the wrapper's behaviour (cdpcontrol_hook_trial);
#   3. the endpoint hardening and API tests on loopback (cdpcontrol_trial).
# Run from the Cowrie working directory so CowrieConfig loads exactly as at runtime.
#
# Step 1 runs as root, and only step 1. The base image byte-compiled /cowrie/cowrie-git/src as root
# before its own USER 999:999 line, so every __pycache__ directory under src (including
# src/cowrie/output/__pycache__) is root:root 0755 and uid 999 cannot add .pyc files to it. Compiling as
# root mirrors that base step: the new .pyc files are root:root 0644 like the image's others, nothing is
# chowned or made writable, and USER is back to 999:999 for the tests and for runtime. The six modules are
# named explicitly: the base .pyc files are checked-hash (built with SOURCE_DATE_EPOCH), which compileall's
# timestamp freshness check always treats as stale, so compiling the whole directory would rewrite all 39
# stock output-plugin .pyc files too.
USER 0:0
RUN ["/cowrie/cowrie-env/bin/python3", "-m", "compileall", "-q", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_core.py", "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_hook.py", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_http.py", "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol.py", \
     "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_trial.py", "/cowrie/cowrie-git/src/cowrie/output/cdpcontrol_hook_trial.py"]
USER 999:999
RUN ["/cowrie/cowrie-env/bin/python3", "-m", "twisted.trial", "--temp-directory=/tmp/_trial_temp", \
     "cowrie.output.cdpcontrol_hook_trial", "cowrie.output.cdpcontrol_trial"]
