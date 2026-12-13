FROM python:3.12-slim
RUN useradd -m app && mkdir /data && chown app /data
WORKDIR /app
COPY server.py .
COPY public ./public
ENV DMS_ENV=production DMS_DATA_DIR=/data PORT=3000
VOLUME /data
EXPOSE 3000
USER app
CMD ["python", "server.py"]
