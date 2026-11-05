#!/usr/bin/env bash
# Generate Python gRPC stubs for Online Boutique's demo.proto into ipsearch/genproto/.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p ipsearch/genproto
python -m grpc_tools.protoc -I protos \
  --python_out=ipsearch/genproto --grpc_python_out=ipsearch/genproto protos/demo.proto
echo "generated ipsearch/genproto/demo_pb2.py and demo_pb2_grpc.py"
