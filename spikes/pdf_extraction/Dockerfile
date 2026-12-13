# Phase 1 spike image (P-07). NOT production. See README.md.
# Built with network; run with --network none, a read-only root filesystem and dropped
# capabilities (README.md "Run").
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore \
    OMP_THREAD_LIMIT=1

# Local OCR engine and language data from the Debian repository (no hosted OCR, OPEN-7).
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng \
 && rm -rf /var/lib/apt/lists/*

# P-07b: Arabic model from tessdata_best (Apache-2.0), fetched at build time and verified against a
# pinned SHA-256 before it is stored. English and OSD stay on the Debian tessdata_fast models, so
# "best" in the spike means: best Arabic model + fast English model.
ADD --checksum=sha256:ab9d157d8e38ca00e7e39c7d5363a5239e053f5b0dbdb3167dde9d8124335896 --chmod=755 \
    https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/ara.traineddata \
    /opt/tessdata_best/ara.traineddata
RUN ln -s /usr/share/tesseract-ocr/5/tessdata/eng.traineddata /opt/tessdata_best/eng.traineddata \
 && ln -s /usr/share/tesseract-ocr/5/tessdata/osd.traineddata /opt/tessdata_best/osd.traineddata

# Hash-pinned wheels only; no source builds, no unpinned transitive dependencies.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes --only-binary=:all: --no-deps -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin spike

WORKDIR /app
COPY *.py /app/
COPY tests /app/tests

USER 10001
ENTRYPOINT ["python", "/app/run_spike.py"]
