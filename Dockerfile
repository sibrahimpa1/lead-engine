FROM python:3.12-slim
WORKDIR /app
COPY requirements-service.txt ./
RUN pip install --no-cache-dir -r requirements-service.txt
COPY leadengine ./leadengine
COPY data ./data
COPY recordings ./recordings
COPY icp.json ./
ENV LEADS_SERVICE=1 LEADS_DB=/app/var/leads.db PYTHONUNBUFFERED=1
RUN useradd --uid 10001 --no-create-home relay && mkdir -p /app/var && chown relay /app/var
USER relay
VOLUME /app/var
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=2)"]
CMD ["uvicorn", "leadengine.api:app", "--host", "0.0.0.0", "--port", "8000"]
