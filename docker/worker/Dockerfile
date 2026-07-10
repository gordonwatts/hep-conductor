FROM ghcr.io/prefix-dev/pixi:latest

WORKDIR /opt/hep-conductor-worker

# Keep provider CLIs outside the project environment but available to Pixi tasks.
ENV NPM_CONFIG_PREFIX=/opt/npm-global
ENV PATH="/opt/npm-global/bin:${PATH}"

COPY pixi.toml pixi.toml
RUN pixi install && pixi run npm install --global @anthropic-ai/claude-code @github/copilot @openai/codex

COPY worker-entrypoint.sh /usr/local/bin/hep-conductor-worker
RUN chmod +x /usr/local/bin/hep-conductor-worker && mkdir -p /opt/hep-conductor-profiles

ENTRYPOINT ["pixi", "run", "--manifest-path", "/opt/hep-conductor-worker/pixi.toml", "hep-conductor-worker"]
