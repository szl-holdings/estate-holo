# SZL Live Estate Hologram - Hugging Face Space. Stdlib HTTP only.
FROM mirror.gcr.io/library/python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=7860
COPY app.py ./app.py
COPY index.html ./index.html
COPY szl-space-hologram.css ./szl-space-hologram.css
COPY szl-space-hologram.js ./szl-space-hologram.js
COPY szl_receipt_feed_client.js receipt-feed.public.json space_node_map.json ./
COPY szl-space-hologram.css szl-space-hologram.js ./
EXPOSE 7860
CMD ["python", "-u", "app.py"]
