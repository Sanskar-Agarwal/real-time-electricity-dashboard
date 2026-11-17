# syntax=docker/dockerfile:1

# Build wheels for the app and its dependencies in a throwaway stage.
FROM python:3.15-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip wheel --wheel-dir /wheels ".[server]"

# Runtime image: no compilers, no source tree, non-root user.
FROM python:3.15-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DASHBOARD_HOST=0.0.0.0
RUN useradd --create-home --uid 10001 app
COPY --from=build /wheels /tmp/wheels
RUN pip install /tmp/wheels/*.whl && rm -rf /tmp/wheels
USER app
WORKDIR /home/app
EXPOSE 8050

# One worker: live state is held in process memory and each worker would
# open its own MQTT subscription. Threads serve concurrent browser sessions.
CMD ["gunicorn", "--bind", "0.0.0.0:8050", "--workers", "1", "--threads", "8", \
     "--access-logfile", "-", "nem_dashboard.dashboard.wsgi:server"]
