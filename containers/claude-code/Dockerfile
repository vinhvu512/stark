# The worker image of the Claude Code harness. It holds no secret; the adapter passes the credential at run time.
FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb

ENV DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git python3 \
    && rm -rf /var/lib/apt/lists/*

# Every program that holds the credential must be unreadable to the worker's user: Linux then refuses that user
# its /proc files, so Bash can neither read the credential nor write to the session's output.
RUN npm install -g @anthropic-ai/claude-code@2.1.333 \
    && install -d -o root -g root -m 0755 /opt/arf/bin \
    && install -o root -g root -m 0711 "$(readlink -f "$(command -v claude)")" /opt/arf/bin/claude \
    && install -o root -g root -m 0711 "$(command -v timeout)" /opt/arf/bin/timeout \
    && npm uninstall -g @anthropic-ai/claude-code \
    && npm cache clean --force

COPY egress_proxy.py /opt/arf/egress_proxy.py
