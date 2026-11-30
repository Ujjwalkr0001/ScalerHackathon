FROM python:3.13-slim
WORKDIR /app
COPY server.py ./
COPY services.py assistant.py ./
COPY speech.py localization.py ./
COPY web ./web
ENV PORT=3000 DATA_DIR=/app/data PYTHONUNBUFFERED=1
EXPOSE 3000
CMD ["python", "server.py"]
