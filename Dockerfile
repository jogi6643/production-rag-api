# ==========================================================
# ShopKart RAG API
#
# Build :  docker build -t shopkart-rag .
# Run   :  docker run -p 8000:8000 --env-file .env shopkart-rag
# ==========================================================

FROM python:3.12-slim

# 1. Python ko container ke liye theek karo
#    PYTHONUNBUFFERED=1  -> print/log turant dikhein, buffer me na ruken
#    PYTHONDONTWRITEBYTECODE=1 -> .pyc files na banein (image chhoti rahe)
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 2. Pehle SIRF requirements copy karo, phir install.
#    Ye line order jaan-boojhkar hai -- neeche "layer caching" me samjhaya hai.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 3. Ab asli code
COPY app/ ./app/
COPY docs/ ./docs/

# 4. Non-root user -- container root ke roop me nahi chalna chahiye
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/chroma_db \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# 5. Docker khud check karega ki container zinda hai ya nahi
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; \
    sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"

# 6. --reload NAHI. Wo sirf dev ke liye hai.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]