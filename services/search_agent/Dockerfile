# Build from the repository root:  docker build -f services/search_agent/Dockerfile .
FROM python:3.12-slim AS build
WORKDIR /app
COPY services/search_agent/requirements.txt .
RUN pip install --no-cache-dir grpcio-tools==1.85.1 \
 && pip install --no-cache-dir --prefix=/install --ignore-installed -r requirements.txt
COPY protos ./protos
COPY ipsearch ./ipsearch
RUN python -m grpc_tools.protoc -I protos \
      --python_out=ipsearch/genproto --grpc_python_out=ipsearch/genproto protos/demo.proto

FROM python:3.12-slim
WORKDIR /app
COPY --from=build /install /usr/local
COPY --from=build /app/ipsearch ./ipsearch
COPY services/search_agent ./services/search_agent
ENV PYTHONPATH=/app:/app/services PYTHONUNBUFFERED=1
USER 1000
EXPOSE 8080
CMD ["uvicorn", "search_agent.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]
