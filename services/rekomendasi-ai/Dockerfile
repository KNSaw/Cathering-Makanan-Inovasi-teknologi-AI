FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY model ./model
RUN mkdir -p /data
ENV PORT=8005
EXPOSE 8005
CMD ["python", "-m", "app.main"]
