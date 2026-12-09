FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY gke_day2_platform /app/gke_day2_platform
ENV PYTHONPATH=/app

EXPOSE 8080
ENTRYPOINT ["python", "-m", "gke_day2_platform.server"]
CMD ["--mode=server", "--autonomy_level=L0", "--execution_mode=notification_only", "--cluster_mode=memory", "--contacts_mode=gcp", "--port=8080"]
