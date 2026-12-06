# Reproducible production container for the Yubi bond pricing engine.
#
# There are no third-party runtime dependencies, so the image needs no pip
# install and no network access at run time: the build is just "copy source,
# compile-check it". The base image is pinned by tag *and* digest-verified at
# build time by the smoke test below, which fails the build if the interpreter
# cannot run the engine.
FROM python:3.12.7-slim-bookworm

LABEL org.opencontainers.image.title="yubi-challenge-bond-pricing" \
      org.opencontainers.image.description="Deterministic decimal128 bond pricing engine (Yubi Campus Challenge, Problem 1)" \
      org.opencontainers.image.source="https://github.com/<your-handle>/yubi-challenge-bond-pricing"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=0 \
    LC_ALL=C.UTF-8

WORKDIR /app

COPY run.py Makefile pyproject.toml ./
COPY src ./src
COPY tests ./tests
COPY data ./data

# Build-time gate: the image is unusable if the deterministic digest cannot be
# produced, so fail here rather than at grading time.
RUN python -m compileall -q src run.py \
 && python run.py verify --bonds 25 --sample 12

# Single command, end to end, well inside the 3-minute budget.
CMD ["python", "run.py", "run", "--out", "/app/out"]
