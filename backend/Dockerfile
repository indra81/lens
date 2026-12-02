FROM python:3.12-slim

# ffmpeg: keyframes, audio extraction, probing. chromaprint (fpcalc): music fingerprints.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --uid 10001 --create-home lens \
 && mkdir -p /data/media /data/work && chown -R lens /data
USER lens

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/srv
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
