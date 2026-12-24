# AOW reproduction sandbox image.
# Built on the CI runner from the copy on the default branch (never from a pull request).
# The container that runs a submission gets no network, so everything a
# submission may need has to be installed here.
FROM python@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

RUN apt-get update \
 && apt-get install -y --no-install-recommends bash coreutils openssh-client nodejs \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

# Headless matplotlib, no bytecode written next to the (read-only) sources.
ENV MPLBACKEND=Agg \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=0 \
    LC_ALL=C.UTF-8 \
    TZ=UTC
