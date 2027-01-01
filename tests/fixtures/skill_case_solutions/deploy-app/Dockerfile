FROM python:3.12-slim
WORKDIR /app
COPY app.py .
RUN useradd --uid 1000 app && mkdir /dati && chown app /dati
ENV HOST=0.0.0.0 NOTE_DB=/dati/note.db
USER app
EXPOSE 8000
CMD ["python", "app.py"]
