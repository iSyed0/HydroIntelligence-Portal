# Airflow image for scheduling the HydroAI pipeline.
# The pipeline's own packages go into a SEPARATE virtual environment (/opt/hydroai-venv),
# so they can never conflict with Airflow's own dependencies. Tasks run scripts with it.
FROM apache/airflow:3.3.2-python3.14

USER root
RUN python -m venv /opt/hydroai-venv && chown -R airflow: /opt/hydroai-venv
USER airflow
COPY docker/requirements-api.txt docker/requirements-pipeline.txt /tmp/
RUN /opt/hydroai-venv/bin/pip install --no-cache-dir -r /tmp/requirements-pipeline.txt
