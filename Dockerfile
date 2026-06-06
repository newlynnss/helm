FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

RUN mkdir -p /data /app/app/static/icons

RUN python -c "
from PIL import Image, ImageDraw, ImageFont
import os

def make_icon(size, path):
    img = Image.new('RGB', (size, size), color=(6, 95, 70))
    draw = ImageDraw.Draw(img)
    # Draw a simple anchor shape approximation
    cx, cy = size // 2, size // 2
    r = size // 3
    draw.ellipse([cx-r, cy-r//2, cx+r, cy+r//2], outline=(212, 175, 55), width=max(2, size//32))
    draw.line([cx, cy-r, cx, cy+r], fill=(212, 175, 55), width=max(2, size//32))
    draw.arc([cx-r, cy-r, cx+r, cy+r], 0, 180, fill=(212, 175, 55), width=max(2, size//32))
    img.save(path)

make_icon(192, '/app/app/static/icons/icon-192.png')
make_icon(512, '/app/app/static/icons/icon-512.png')
make_icon(180, '/app/app/static/icons/apple-touch-icon.png')
print('Icons generated.')
"

ENV DATA_DIR=/data
ENV SECRET_KEY=change-me-in-production-use-a-long-random-string
ENV PORT=8000

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
