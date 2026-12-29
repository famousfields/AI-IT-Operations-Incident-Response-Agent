FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY pyproject.toml ./
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations
RUN pip install --no-cache-dir .

# Least privilege: the API needs no root access.
RUN useradd --system --no-create-home appuser
USER appuser

EXPOSE 8000
# `python -m` puts /app first on the path, so alembic.ini is found next to the app package.
CMD ["sh", "-c", "python -m alembic upgrade head && exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000"]
