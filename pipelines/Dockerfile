FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system app \
    && useradd --system --gid app --no-create-home --shell /usr/sbin/nologin app

COPY --chown=app:app gke_day2_platform /app/gke_day2_platform

USER app

EXPOSE 8080
ENTRYPOINT ["python", "-m", "gke_day2_platform.server"]
CMD ["--mode=server", "--autonomy_level=L0", "--execution_mode=notification_only", "--cluster_mode=memory", "--contacts_mode=gcp", "--port=8080"]
