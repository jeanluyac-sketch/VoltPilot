FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VOLTPILOT_OUTPUT_DIR=/tmp/voltpilot

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY voltpilot ./voltpilot

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && voltpilot --check

# Non-root runtime user for safer MCP container hosting (Smithery / Glama / Docker MCP)
RUN useradd -m -u 1000 voltpilot \
    && mkdir -p /tmp/voltpilot \
    && chown -R voltpilot:voltpilot /tmp/voltpilot /app

USER voltpilot

ENTRYPOINT ["voltpilot"]
CMD ["--transport", "stdio"]
