FROM python:3.12-slim

WORKDIR /app
COPY . /app

ENV CRUCIBLE_HOST=0.0.0.0
ENV CRUCIBLE_PORT=8420
ENV CRUCIBLE_DATA_DIR=/data

VOLUME ["/data"]
EXPOSE 8420

CMD ["python", "run.py", "--host", "0.0.0.0", "--port", "8420"]
