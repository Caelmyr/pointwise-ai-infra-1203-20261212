FROM python:3.11-slim

WORKDIR /app
COPY . /app
ENV PYTHONPATH=/app/src
EXPOSE 24420
CMD ["python3", "-m", "windmerge", "serve", "--db", "/tmp/windmerge.sqlite3", "--host", "0.0.0.0", "--port", "24420"]
