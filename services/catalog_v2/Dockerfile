# Build from the repository root:  docker build -f services/catalog_v2/Dockerfile .
FROM python:3.12-slim AS build
WORKDIR /app
COPY services/catalog_v2/requirements.txt .
RUN pip install --no-cache-dir grpcio-tools==1.86.0 \
 && pip install --no-cache-dir --prefix=/install --ignore-installed -r requirements.txt
COPY protos ./protos
COPY ipsearch ./ipsearch
RUN python -m grpc_tools.protoc -I protos \
      --python_out=ipsearch/genproto --grpc_python_out=ipsearch/genproto protos/demo.proto

FROM python:3.12-slim
WORKDIR /app
COPY --from=build /install /usr/local
COPY --from=build /app/ipsearch ./ipsearch
COPY services/catalog_v2 ./services/catalog_v2
ENV PYTHONPATH=/app:/app/services PYTHONUNBUFFERED=1
USER 1000
EXPOSE 3550
CMD ["python", "-m", "catalog_v2.server"]
