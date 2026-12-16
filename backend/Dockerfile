# 소스보다 의존성 명세를 먼저 복사해 코드만 바뀌면 기존 설치 계층을 재사용한다.
FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements-dev.lock pyproject.toml ./
RUN pip install --no-cache-dir -r requirements-dev.lock
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini docker-entrypoint.py ./
RUN pip install --no-deps -e . && useradd --create-home --uid 10001 office && mkdir /app/storage /app/operations && chown office:office /app/storage /app/operations && chmod 700 /app/operations
USER office
EXPOSE 8000
CMD ["python", "docker-entrypoint.py"]
