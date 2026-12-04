FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi<0.130" "uvicorn<0.40"
COPY leadengine ./leadengine
COPY data ./data
COPY recordings ./recordings
COPY icp.json ./
ENV LEADS_SERVICE=1 LEADS_DB=/app/var/leads.db
RUN mkdir -p /app/var
EXPOSE 8000
CMD ["uvicorn", "leadengine.api:app", "--host", "0.0.0.0", "--port", "8000"]
