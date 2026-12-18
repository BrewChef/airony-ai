FROM python@sha256:2409290aa375de35f6492db84c700067d5c4c2aacfaf770c155d7528fb68bcf1

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1

WORKDIR /opt/airony-python

COPY requirements.txt .

RUN python -m pip install \
    --no-cache-dir \
    --only-binary=:all: \
    -r requirements.txt \
    && python -m pip check

USER 10001:10001

WORKDIR /tmp

CMD ["python"]
