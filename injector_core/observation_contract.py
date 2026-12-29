"""Versioned files exchanged by the local recorder and Verifier."""
import json
import math

from jsonschema import Draft202012Validator

from .registry import RegistryError, SCHEMA_PATH, _parse_json

MAX_OBSERVATION_BYTES = 2 * 1024 * 1024
_SCHEMA = json.loads(SCHEMA_PATH.with_name("http-observation-v1.schema.json").read_text(encoding="utf-8"))
_VALIDATOR = Draft202012Validator(_SCHEMA)


def _document_name(kind):
    return "verification suite" if kind == "suite" else f"HTTP {kind}"


def response_matches(expected, actual):
    fields = actual.get("fields", {})
    wanted = expected.get("fields", {})
    return (actual["status"] == expected["status"] and fields.keys() == wanted.keys()
            and actual.get("location") == expected.get("location")
            and all(type(fields[key]) is type(value) and fields[key] == value for key, value in wanted.items()))


def _binding_slot(request, pointer):
    tokens = [item.replace("~1", "/").replace("~0", "~") for item in pointer[1:].split("/")]
    if tokens[0] == "path" and len(tokens) == 2:
        parent = request["path"].partition("?")[0].split("/")
    elif tokens[0] == "json":
        parent = request
    else:
        raise RegistryError("bind a JSON value or a path segment")
    try:
        for token in tokens[:-1] if tokens[0] == "json" else ():
            parent = parent[int(token)] if isinstance(parent, list) and token.isdecimal() else parent[token]
        key = tokens[-1]
        if isinstance(parent, list):
            if not key.isascii() or not key.isdecimal() or str(int(key)) != key or tokens[0] == "path" and key == "0":
                raise ValueError
            key = int(key)
        if not isinstance(parent, (list, dict)) or parent[key] != "{value}":
            raise ValueError
    except (ValueError, TypeError, IndexError, KeyError, OverflowError) as error:
        raise RegistryError("binding destination must select a {value} placeholder") from error
    return parent, key


def validate_document(data, kind):
    trace = isinstance(data, dict) and data.get("schemaVersion") == 2
    response = isinstance(data, dict) and data.get("schemaVersion") == 3
    prefix = "trace" if trace else "response" if response else ""
    definition = prefix + kind.capitalize() if prefix and kind in ("scenario", "observation") else kind
    error = next(_VALIDATOR.descend(data, _SCHEMA["$defs"][definition]), None)
    if error:
        location = "/".join(map(str, error.path)) or "document"
        raise RegistryError(f"invalid {_document_name(kind)} at {location}")
    if kind == "scenario" and response:
        for index, step in enumerate([*data.get("setup", []), data]):
            request = step["request"]
            for pointer, source in request.get("bindings", {}).items():
                if type(source["step"]) is not int or source["step"] > index:
                    raise RegistryError("a binding must reference an earlier step")
                _binding_slot(request, pointer)
    if kind == "scenario" and trace:
        if any("location" in step.get("expect", {}) for step in [data, *data.get("stateChecks", [])]):
            raise RegistryError("location checks require a schemaVersion 3 HTTP scenario")
        trace_options = data["trace"]
        event_checks = trace_options.get("eventCounts", [])
        links = trace_options.get("kafkaLinks", [])
        if len({(link["publisher"], link["consumer"], link["topic"], link["field"]) for link in links}) != len(links):
            raise RegistryError("Kafka links must be unique")
        identifiers = [check["id"] for checks in (data.get("stateChecks", []), event_checks, links)
                       for check in checks]
        if "response" in identifiers or len(set(identifiers)) != len(identifiers):
            raise RegistryError("scenario check IDs must be unique and cannot use 'response'")
        if trace_options.get("settleSeconds", 0) >= trace_options["timeoutSeconds"]:
            raise RegistryError("trace settleSeconds must be less than timeoutSeconds")
        if len({tuple(sorted(check["match"].items())) for check in event_checks}) != len(event_checks):
            raise RegistryError("trace event count selectors must be unique")
        if any(check["count"] == 0 and check["match"]["event"] != "sql_count"
               and check["match"] in trace_options["requiredEvents"] for check in event_checks):
            raise RegistryError("a required trace event cannot have a count of zero")
    if kind == "scenario" and len(set(data.get("targetFields", [])) | data.get("expect", {}).get("fields", {}).keys()) > 16:
        raise RegistryError("too many target response fields")
    if kind == "observation":
        fields = [(data["target"] or {}).get("fields", {})] + [call[key] for call in data.get("calls", [])
                                               for key in ("requestFields", "responseFields")]
        fields.extend(check[key].get("fields", {}) for check in data.get("checks", [])
                      for key in ("actual", "expected") if key in check)
        if any(isinstance(value, float) and not math.isfinite(value)
               for values in fields for value in values.values()):
            raise RegistryError("invalid HTTP observation numeric field")
        for check in data.get("checks", []):
            if check["verdict"] == "INCONCLUSIVE":
                continue
            actual = check.get("actual")
            expected = check["expected"]
            if actual is None:
                raise RegistryError("missing behavior check evidence")
            matched = actual == expected if "count" in expected else response_matches(expected, actual)
            if matched != (check["verdict"] == "PASS"):
                raise RegistryError("behavior verdict is inconsistent with the recorded evidence")
        if trace:
            ids = [check["id"] for check in data.get("checks", [])]
            if len(set(ids)) != len(ids):
                raise RegistryError("trace observation has duplicate check IDs")
            services = {data["targetNode"], *(event["service"] for event in data["events"]),
                        *(event["service"] for event in data["missingEvents"])}
            if not services <= data["variants"].keys():
                raise RegistryError("trace service is outside the selected variants")
        elif response:
            if data["targetNode"] not in data["variants"]:
                raise RegistryError("HTTP target is outside the selected variants")
            checks = data["checks"]
            order = [f"setup-{index}" for index in range(1, len(checks))] + ["response"]
            if checks[-1]["id"] != "response":
                order[-1] = f"setup-{len(checks)}"
                if checks[-1]["verdict"] == "PASS":
                    raise RegistryError("missing final replay check")
            if ([check["id"] for check in checks] != order
                    or any(check["verdict"] != "PASS" for check in checks[:-1])):
                raise RegistryError("invalid replay step order")
            check = checks[-1]
            actual = check.get("actual")
            if actual is not None and not response_matches(data["target"], actual):
                raise RegistryError("HTTP check differs from the recorded target response")
        elif not all(data["edge"][key] in data["variants"] for key in ("caller", "dependency")):
            raise RegistryError("observation edge is outside the selected variants")
    return data


def decode_document(content, kind):
    if not isinstance(content, str):
        raise RegistryError(f"{_document_name(kind)} must be JSON text")
    if len(content.encode("utf-8")) > MAX_OBSERVATION_BYTES:
        raise RegistryError(f"{_document_name(kind)} exceeds the 2 MiB file limit")
    return validate_document(_parse_json(content), kind)


def read_document_bytes(path, kind):
    if not path.is_file():
        raise RegistryError(f"select an existing {_document_name(kind)} file")
    with path.open("rb") as stream:
        content = stream.read(MAX_OBSERVATION_BYTES + 1)
    if len(content) > MAX_OBSERVATION_BYTES:
        raise RegistryError(f"{_document_name(kind)} exceeds the 2 MiB file limit")
    return content


def read_document(path, kind):
    return decode_document(read_document_bytes(path, kind).decode("utf-8"), kind)
