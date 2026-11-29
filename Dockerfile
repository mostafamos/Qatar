FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.lock ./
# Optional build-network CA. BuildKit secrets stay outside the image.
RUN --mount=type=secret,id=proxy_ca --mount=type=cache,target=/root/.cache/pip \
    if [ -f /run/secrets/proxy_ca ]; then export PIP_CERT=/run/secrets/proxy_ca; fi; \
    pip install --no-deps -r requirements.lock setuptools==80.9.0
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir --no-build-isolation --no-deps . && pip check
COPY registry ./registry
RUN chmod -R a+rX registry
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["python", "-m", "qatar_mcp.cli"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
