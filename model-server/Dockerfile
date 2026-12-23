FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
ENV PYTHONUNBUFFERED=1 MLFLOW_DISABLE_AGENT_HINT=1 HOME=/tmp
ARG REVISION=unknown
ENV IMAGE_REVISION=$REVISION
USER 1000
EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080", "--log-level", "warning"]
