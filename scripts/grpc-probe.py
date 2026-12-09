"""OTLP gRPC probe run inside the ingest-auth container: prints OK or the gRPC status name.

Usage: grpc-probe.py bad|good   (good reads TOK and BODY from the environment)
"""
import os, sys, time, grpc
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2

def call(token):
    channel = grpc.insecure_channel("127.0.0.1:4317")
    export = channel.unary_unary("/opentelemetry.proto.collector.logs.v1.LogsService/Export",
                                 request_serializer=lambda m: m.SerializeToString(),
                                 response_deserializer=logs_service_pb2.ExportLogsServiceResponse.FromString)
    request = logs_service_pb2.ExportLogsServiceRequest()
    record = request.resource_logs.add().scope_logs.add().log_records.add()
    record.time_unix_nano = time.time_ns()
    record.body.string_value = os.environ.get("BODY", "grpc smoke")
    try:
        export(request, metadata=(("authorization", "Bearer " + token),), timeout=10)
        return "OK"
    except grpc.RpcError as exc:
        return exc.code().name

print(call("wrong-token") if sys.argv[1] == "bad" else call(os.environ["TOK"]))
