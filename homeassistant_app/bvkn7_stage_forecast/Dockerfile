FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r /app/requirements.txt

COPY app.py /app/app.py
COPY scripts/ /app/scripts/
COPY data/ /app/data/

EXPOSE 8000
CMD ["python", "/app/app.py"]
