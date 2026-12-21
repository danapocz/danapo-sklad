ARG BUILD_FROM
FROM $BUILD_FROM
RUN apk add --no-cache python3 tzdata py3-pillow font-dejavu
ENV TZ=Europe/Prague
COPY app /app
WORKDIR /app
CMD ["python3", "-u", "/app/server.py"]
