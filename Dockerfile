# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RESEARCH_LOOP_CONFIG=/workspace/config.yaml

WORKDIR /app

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin research \
    && mkdir -p /workspace \
    && chown research:research /workspace

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY examples ./examples
COPY config.example.yaml ./

RUN pip install --no-cache-dir . \
    && chown -R research:research /app

USER research
WORKDIR /workspace
VOLUME ["/workspace"]

ENTRYPOINT ["research-loop"]
CMD ["--help"]
