FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Shanghai
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY core/ core/
COPY collector/ collector/
RUN useradd -r -u 10002 app && chown -R app /app
USER app
CMD ["python", "-m", "collector.main"]
