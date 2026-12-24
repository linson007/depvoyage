# Pin the base image by digest in your registry before production use.
FROM python:3.12-slim
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY requirements ./requirements
COPY depvoyage ./depvoyage
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir ".[hub]" \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin depvoyage
WORKDIR /
USER 10001
ENTRYPOINT ["python", "-m"]
CMD ["depvoyage.hub", "--help"]
