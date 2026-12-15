FROM python:3.12-slim
WORKDIR /app
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ .
ENV PYTHONUNBUFFERED=1
CMD ["uvicorn", "main:app", "--host", "127.0.0.1", "--port", "3040", "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1"]
