FROM apache/airflow:3.1.8-python3.11

USER root
# Previous mc installation kept as comments for reference:
# RUN apt-get update && apt-get install -y --no-install-recommends curl \
#     && rm -rf /var/lib/apt/lists/*
# RUN ARCH=$(dpkg --print-architecture) \
#     && curl -fsSL "https://dl.min.io/aistor/mc/release/linux-${ARCH}/mc" -o /usr/local/bin/mc \
#     && chmod +x /usr/local/bin/mc
# English: this download failed when the HTTP/2 connection was interrupted. The Airflow DAG uses boto3,
# and the pipeline accesses MinIO through its Python SDK, so no Airflow task needs the mc executable.

USER airflow
# boto3 is used by the DAG itself (Airflow stays pinned so pip never changes it)
RUN pip install --no-cache-dir "apache-airflow==3.1.8" boto3

# your pipeline gets its OWN virtualenv, so its libraries cannot conflict with Airflow's
COPY requirements-pipeline.txt /tmp/requirements-pipeline.txt
RUN python -m venv /home/airflow/pipeline-venv \
    && /home/airflow/pipeline-venv/bin/pip install --no-cache-dir -r /tmp/requirements-pipeline.txt

WORKDIR /opt/airflow
