FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt
COPY cows.py ./
COPY static ./static

RUN useradd --uid 1000 --create-home cows && install -d -o cows -g cows /data
USER cows
VOLUME /data
ENV PYTHONUNBUFFERED=1
EXPOSE 61472

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD \
  ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:61472/health', timeout=4)"]
CMD ["uvicorn", "cows:app", "--host", "0.0.0.0", "--port", "61472", "--no-access-log"]
