# HydroAI API image (FastAPI). Built by docker-compose.yml from the HydroAI folder.
# Python 3.14 + the same package versions as development, so trained models load unchanged.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY docker/requirements-api.txt /tmp/requirements-api.txt
RUN pip install --no-cache-dir -r /tmp/requirements-api.txt

COPY backend /app/backend
# models/ and outputs/ are mounted at run time (docker-compose.yml), not baked into the image.

RUN useradd --create-home hydroai
USER hydroai
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=4)"
CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
