# MLflow tracking server + model registry for the Docker setup.
FROM python:3.14-slim
RUN pip install --no-cache-dir mlflow==3.18.0
EXPOSE 5000
CMD ["mlflow", "server", "--host", "0.0.0.0", "--port", "5000", \
     "--backend-store-uri", "sqlite:////mlflow/mlflow.db", \
     "--artifacts-destination", "/mlflow/artifacts", "--serve-artifacts", \
     "--allowed-hosts", "*"]
