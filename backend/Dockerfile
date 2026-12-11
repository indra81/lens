FROM python:3.12-slim

# ffmpeg: keyframes, audio extraction, probing. chromaprint (fpcalc): music fingerprints.
# tesseract: reads slides Gemini won't copy (its recitation check on quoted scripture, lyrics...),
# and finds text that appears over an unchanged picture. The script models read every language
# written in their script (worker/pipeline.py, OCR_BASE_SCRIPTS); about 330 MB together.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libchromaprint-tools tesseract-ocr tesseract-ocr-eng \
      tesseract-ocr-script-latn tesseract-ocr-script-grek tesseract-ocr-script-cyrl \
      tesseract-ocr-script-arab tesseract-ocr-script-hebr tesseract-ocr-script-syrc tesseract-ocr-script-thaa \
      tesseract-ocr-script-deva tesseract-ocr-script-beng tesseract-ocr-script-guru tesseract-ocr-script-gujr \
      tesseract-ocr-script-orya tesseract-ocr-script-taml tesseract-ocr-script-telu tesseract-ocr-script-knda \
      tesseract-ocr-script-mlym tesseract-ocr-script-sinh tesseract-ocr-script-tibt \
      tesseract-ocr-script-thai tesseract-ocr-script-laoo tesseract-ocr-script-khmr tesseract-ocr-script-mymr \
      tesseract-ocr-script-viet tesseract-ocr-script-hans tesseract-ocr-script-hant tesseract-ocr-script-jpan \
      tesseract-ocr-script-hang tesseract-ocr-script-geor tesseract-ocr-script-armn tesseract-ocr-script-ethi \
      tesseract-ocr-script-cans tesseract-ocr-script-cher tesseract-ocr-script-frak \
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
