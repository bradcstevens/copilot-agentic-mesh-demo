"""Allowlisted diagnostic records shared by capture and atomic publication."""

from datetime import datetime
import json
import math
from pathlib import Path
import re
import runpy


MAX_LINE_BYTES = 8192
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
SOURCES = {
    "pre-destroy": {"capture", "system", "console", "metric"},
    "deploy-failures": {"deployment"},
}
SYSTEM_FIELDS = {
    "TimeStamp", "Type", "ContainerAppName", "RevisionName", "ReplicaName",
    "Msg", "Reason", "EventSource", "Count",
}
SYSTEM_IDENTITIES = {"ContainerAppName", "RevisionName", "ReplicaName"}
NORMALIZE = runpy.run_path(str(Path(__file__).with_name("ci-redact.py")))["normalize"]
PROVISIONING_COMPLETE = {"succeeded", "failed", "canceled"}
PROVISIONING_PENDING = {"accepted", "running", "creating", "updating", "deleting", "inprogress", "notstarted"}
PROVISIONING_OPERATIONS = {
    "notspecified", "create", "delete", "waiting", "azureasyncoperationwaiting",
    "resourcecachewaiting", "action", "read", "evaluatedeploymentoutput", "deploymentcleanup",
}


def text(value):
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_LINE_BYTES:
        raise ValueError("Invalid diagnostic text.")
    value = NORMALIZE(value)
    if len(value.encode("utf-8")) > MAX_LINE_BYTES:
        raise ValueError("Invalid normalized diagnostic text.")
    if any(ord(character) < 32 and character not in '\n\x0d\x09' for character in value):
        raise ValueError("Invalid diagnostic control character.")
    return value


def timestamp(value, require_timezone=True):
    value = text(value)
    go_utc = re.fullmatch(
        r"([0-9]{4}-[0-9]{2}-[0-9]{2}) ([0-9]{2}:[0-9]{2}:[0-9]{2})"
        r"(\.[0-9]{1,9})? \+0000 UTC", value,
    )
    if go_utc:
        value = f"{go_utc[1]}T{go_utc[2]}{go_utc[3] or ''}+00:00"
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if require_timezone and instant.tzinfo is None:
        raise ValueError("Diagnostic timestamp lacks a timezone.")
    return instant.isoformat()


def fields(value, allowed, required):
    if not isinstance(value, dict) or set(value) - allowed or not required <= value.keys():
        raise ValueError("Unrecognized diagnostic fields.")
    return value


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate diagnostic field.")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("Non-finite diagnostic value.")


def load_json(value):
    if len(value.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("Diagnostic source exceeds its limit.")
    for line in value.splitlines():
        if len(line.encode("utf-8")) > MAX_LINE_BYTES:
            raise ValueError("Diagnostic line exceeds its limit.")
    return json.loads(value, object_pairs_hook=no_duplicates, parse_constant=reject_constant)


def load_response(value):
    if len(value.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise ValueError("Diagnostic response exceeds its limit.")
    return json.loads(value, object_pairs_hook=no_duplicates, parse_constant=reject_constant)


def resource_objects(value, required):
    if not isinstance(value, list):
        raise ValueError("Resource discovery must return an array.")
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Unrecognized resource discovery object.")
        for key, kind in required.items():
            if not isinstance(item.get(key), kind):
                raise ValueError("Resource discovery lacks a required field.")
            if kind is str:
                if not text(item[key]).strip():
                    raise ValueError("Resource discovery has an empty identity field.")
        tags = item.get("tags")
        if tags is not None:
            if not isinstance(tags, dict):
                raise ValueError("Invalid resource tags.")
            for key, tag in tags.items():
                text(key)
                text(tag)
    return value


def metric_response(value):
    fields(value, {"cost", "interval", "namespace", "resourceregion", "timespan", "value"}, {"value"})
    for key in value.keys() - {"value", "cost"}:
        text(value[key])
    if "cost" in value and (type(value["cost"]) not in (int, float)
                            or not math.isfinite(value["cost"])):
        raise ValueError("Invalid metric cost.")
    if not isinstance(value["value"], list):
        raise ValueError("Invalid metric list.")
    for metric in value["value"]:
        fields(metric, {
            "name", "timeseries", "errorCode", "errorMessage", "id", "type", "unit",
            "displayDescription", "resourceGroup",
        }, {"name", "timeseries"})
        for key in metric.keys() - {"name", "timeseries"}:
            if metric[key] is not None:
                text(metric[key])
        metric_name(metric["name"])
        if not isinstance(metric["timeseries"], list):
            raise ValueError("Invalid metric series.")
        for series in metric["timeseries"]:
            fields(series, {"metadatavalues", "data"}, {"metadatavalues", "data"})
            if not isinstance(series["metadatavalues"], list) or not isinstance(series["data"], list):
                raise ValueError("Invalid metric data.")
            dimensions = set()
            for dimension in series["metadatavalues"]:
                fields(dimension, {"name", "value"}, {"name", "value"})
                metric_name(dimension["name"])
                text(dimension["value"])
                name = dimension["name"]["value"].casefold()
                if name not in {"statuscode", "modeldeploymentname"} or name in dimensions:
                    raise ValueError("Unrecognized metric dimension.")
                dimensions.add(name)
            for bucket in series["data"]:
                fields(bucket, {"timeStamp", "total"}, {"timeStamp"})
                timestamp(bucket["timeStamp"])
                number = bucket.get("total")
                if number is not None and (type(number) not in (int, float) or not math.isfinite(number)):
                    raise ValueError("Invalid metric total.")
    return value


def metric_name(value):
    fields(value, {"value", "localizedValue"}, {"value"})
    for item in value.values():
        text(item)


def deployment_error(value):
    if isinstance(value, str):
        return text(value)
    if isinstance(value, list):
        for item in value:
            deployment_error(item)
        return value
    fields(value, {"error", "code", "message", "target", "details", "status"}, set())
    if not value:
        raise ValueError("Empty deployment error.")
    for key, item in value.items():
        if key in {"error", "details"}:
            deployment_error(item)
        else:
            item = text(item)
    return value


def provisioning_state(value):
    state = text(value).casefold()
    if state not in PROVISIONING_COMPLETE | PROVISIONING_PENDING:
        raise ValueError("Unrecognized provisioning state.")
    return state


def provisioning_message(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            parsed = load_json(value)
        except ValueError:
            if value.lstrip().startswith(("{", "[")):
                raise ValueError("Invalid structured provisioning error.") from None
        else:
            value = parsed
    return deployment_error(value)


def provisioning_operations(value):
    if not isinstance(value, list):
        raise ValueError("Provisioning operations must be an array.")
    result = []
    for operation in value:
        fields(operation, {"id", "operationId", "properties"}, {"properties"})
        for key in operation.keys() - {"properties"}:
            text(operation[key])
        properties = fields(operation["properties"], {
            "provisioningState", "provisioningOperation", "timestamp", "duration",
            "serviceRequestId", "statusCode", "statusMessage", "targetResource", "request", "response",
        }, {"provisioningState"})
        state = provisioning_state(properties["provisioningState"])
        for key in properties.keys() - {"provisioningState", "statusMessage", "targetResource",
                                       "request", "response"}:
            if properties[key] is not None:
                text(properties[key])
                if key == "timestamp":
                    timestamp(properties[key])
                if (key == "provisioningOperation"
                        and text(properties[key]).casefold() not in PROVISIONING_OPERATIONS):
                    raise ValueError("Unrecognized provisioning operation.")
        target = properties.get("targetResource")
        if target is not None:
            fields(target, {"id", "resourceType", "resourceName", "apiVersion", "symbolicName",
                            "extension", "identifiers"}, set())
            target = {key: text(item) for key, item in target.items() if item is not None}
            if {"extension", "identifiers"} & target.keys():
                raise ValueError("Unsupported structured provisioning target.")
        for key in ("request", "response"):
            message = properties.get(key)
            if message is not None:
                fields(message, {"content"}, {"content"})
                if message["content"] is not None:
                    text(message["content"])
        normalized = {
            **properties, "provisioningState": state, "targetResource": target or {},
            "statusMessage": provisioning_message(properties.get("statusMessage")),
        }
        result.append({**operation, "properties": normalized})
    return result


def record(source, value):
    if source == "system":
        fields(value, SYSTEM_FIELDS, {"TimeStamp", "Msg"})
        result = {}
        for key, item in value.items():
            if key == "Count":
                if type(item) is not int or item < 0:
                    raise ValueError("Invalid system event count.")
            elif key in SYSTEM_IDENTITIES and item is None:
                continue
            else:
                text(item)
            if key not in SYSTEM_IDENTITIES:
                result[key] = timestamp(item) if key == "TimeStamp" else item
        return result
    if source == "console":
        fields(value, {"TimeStamp", "Log"}, {"TimeStamp", "Log"})
        # CLI connection records use local ISO timestamps without a timezone.
        return {"TimeStamp": timestamp(value["TimeStamp"], require_timezone=False),
                "Log": text(value["Log"])}
    if source in {"capture", "deployment"}:
        fields(value, {"message"}, {"message"})
        return {"message": text(value["message"])}
    if source == "metric":
        keys = {"metric", "aggregation", "time_bucket", "value"}
        fields(value, keys, keys)
        name = text(value["metric"])
        base, _, suffix = name.partition(".HTTP")
        if base not in {"AzureOpenAIRequests", "ProcessedPromptTokens", "GeneratedTokens", "ModelCapacity"}:
            raise ValueError("Unrecognized diagnostic metric.")
        if suffix and (base != "AzureOpenAIRequests" or len(suffix) != 3
                       or not suffix.isascii() or not suffix.isdigit() or not 100 <= int(suffix) <= 599):
            raise ValueError("Invalid diagnostic HTTP status.")
        if name != base and not suffix:
            raise ValueError("Invalid diagnostic metric suffix.")
        aggregation = "Allocation" if base == "ModelCapacity" else "Total"
        if value["aggregation"] != aggregation:
            raise ValueError("Invalid diagnostic aggregation.")
        number = value["value"]
        if type(number) not in (int, float) or not math.isfinite(number):
            raise ValueError("Invalid diagnostic metric value.")
        return {**value, "time_bucket": timestamp(value["time_bucket"])}
    raise ValueError("Unrecognized diagnostic source.")


def encode(source, value):
    result = json.dumps({"source": source, "record": record(source, value)},
                        ensure_ascii=False, allow_nan=False)
    if len(result.encode("utf-8")) > MAX_LINE_BYTES:
        raise ValueError("Diagnostic line exceeds its limit.")
    return result


def decode_lines(value, allowed):
    if len(value.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise ValueError("Diagnostic source exceeds its limit.")
    result = []
    for line in value.splitlines():
        if not line.strip():
            continue
        envelope = load_json(line)
        fields(envelope, {"source", "record"}, {"source", "record"})
        source = envelope["source"]
        if not isinstance(source, str) or source not in allowed:
            raise ValueError("Unexpected diagnostic source.")
        result.append((source, record(source, envelope["record"])))
    if not result:
        raise ValueError("Diagnostic source is empty.")
    return result
