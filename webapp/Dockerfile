FROM python:3.12-slim

WORKDIR /app

COPY webapp/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY webapp/server.py ./server.py
COPY webapp/static ./static

EXPOSE 8080

CMD ["python", "server.py"]
