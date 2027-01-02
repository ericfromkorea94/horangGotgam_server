FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng tesseract-ocr-kor && rm -r /var/lib/apt/lists/*
RUN pip install --no-cache-dir Flask==3.1.2 flask-cors==6.0.2 gunicorn==27.0.1 tzdata Pillow==13.0.0
COPY admin_auth.py order_requests.py orders.py store_settings.py horangApp_admin.py dev_store.py sheet_rows.py google_ocr.py ./
CMD ["gunicorn","-w","2","-b","0.0.0.0:5008","horangApp_admin:app"]
