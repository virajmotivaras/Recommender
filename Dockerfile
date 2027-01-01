FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATABASE_PATH=/data/grocery.db
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home collector && mkdir /data && chown collector:collector /data
COPY grocery ./grocery
COPY frontend ./frontend
COPY --chown=collector:collector shared ./shared
USER collector
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"
ENTRYPOINT ["python", "-m", "grocery"]
CMD ["serve", "--host", "0.0.0.0"]
