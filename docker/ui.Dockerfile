FROM node:22-alpine

WORKDIR /app

COPY ui/README.md ./

CMD ["sh", "-c", "echo 'SIGNALTRACE UI placeholder' && sleep infinity"]
