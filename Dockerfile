FROM python:3.12-slim
WORKDIR /app
COPY dashboard ./dashboard
COPY static ./static
ENV DASH_HOST=0.0.0.0 DASH_PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
VOLUME /app/data
CMD ["python", "-m", "dashboard"]
