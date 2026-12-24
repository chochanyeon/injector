"""Read Kafka log-end offsets inside a sandbox-owned Podman container."""
import re
from uuid import uuid4

from . import runtime, sandbox
from .registry import RegistryError


_TOOLS = {
    "apache": "/opt/kafka/bin",
    "bitnami": "/opt/bitnami/kafka/bin",
}
_MAX_PARTITIONS = 4096


def _checkpoint(session, identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise sandbox.SandboxError("invalid_kafka_checkpoint", "select a checkpoint ID from Kafka offsets")
    path = session.directory / "kafka-offsets" / f"{identifier}.json"
    runtime._artifact_path(session.directory, path)
    return path


def _topic_metadata(text, topic):
    rows = re.findall(r"^\s*Topic:\s+" + re.escape(topic)
                      + r"\s+TopicId:\s+([A-Za-z0-9_-]{22})\s+PartitionCount:\s+(\d{1,5})\b", text, re.M)
    if len(rows) != 1 or not 1 <= int(rows[0][1]) <= _MAX_PARTITIONS:
        raise sandbox.SandboxError("kafka_metadata_unavailable", "expected one topic ID and a supported partition count")
    identifier, partitions = rows[0]
    return identifier, int(partitions)


def _offsets(text, topic, partitions):
    offsets = {}
    for line in text.splitlines():
        match = re.fullmatch(re.escape(topic) + r":(\d{1,5}):(\d{1,19})", line.strip())
        if not match:
            continue
        partition, offset = map(int, match.groups())
        if partition in offsets or offset >= 2**63:
            raise sandbox.SandboxError("kafka_offsets_unavailable", "ambiguous Kafka partition offsets")
        offsets[partition] = offset
    if offsets.keys() != set(range(partitions)):
        raise sandbox.SandboxError("kafka_offsets_unavailable", "the tool did not return offsets for every partition")
    return [offsets[index] for index in range(partitions)]


def _query(container, layout, command, port, topic, *args, timeout=8):
    try:
        return runtime._podman(["exec", container, f"{_TOOLS[layout]}/{command}",
                               "--bootstrap-server", f"127.0.0.1:{port}", "--topic", topic, *args], timeout=timeout)
    except (OSError, RegistryError) as error:
        raise sandbox.SandboxError("kafka_query_failed", "check the Kafka CLI layout, local listener and topic") from error


def _describe(container, topic, port, layout):
    return _topic_metadata(_query(container, layout, "kafka-topics.sh", port,
                                 "^" + re.escape(topic) + "$", "--describe"), topic)


def _read_topic(container, topic, port, layout):
    topic_id, count = _describe(container, topic, port, layout)
    positions = _offsets(_query(container, layout, "kafka-get-offsets.sh", port,
                               "^" + re.escape(topic) + "$", "--time", "-1"), topic, count)
    if _describe(container, topic, port, layout) != (topic_id, count):
        raise sandbox.SandboxError("kafka_metadata_changed", "the topic changed during the checkpoint read")
    return topic_id, positions


def _sample_records(container, topic, port, layout, partition, start, end, limit):
    sample = {"partition": partition, "startOffset": start, "endOffsetExclusive": end,
              "isolation": "read_committed", "offsets": []}
    count = min(limit, end - start)
    if count:
        text = _query(container, layout, "kafka-console-consumer.sh", port, topic,
                      "--partition", str(partition), "--offset", str(start), "--max-messages", str(count),
                      "--timeout-ms", "4000", "--consumer-property", "enable.auto.commit=false",
                      "--consumer-property", "isolation.level=read_committed",
                      "--consumer-property", "auto.offset.reset=none",
                      "--property", "print.offset=true", "--property", "print.value=false", timeout=12)
        for line in text.splitlines():
            if match := re.fullmatch(r"Offset:(\d{1,19})", line.strip()):
                offset = int(match[1])
                if start <= offset < end:
                    if sample["offsets"] and offset <= sample["offsets"][-1]:
                        raise sandbox.SandboxError("kafka_records_unavailable", "record offsets are out of order")
                    sample["offsets"].append(offset)
            elif line.strip():
                raise sandbox.SandboxError("kafka_records_unavailable", "the console reader returned unexpected output")
    sample["status"] = "complete" if len(sample["offsets"]) == end - start else "partial"
    return sample


def _compare(previous, current):
    before = previous.get("offsets")
    after = current["offsets"]
    if (not isinstance(before, list) or len(before) != len(after)
            or any(type(offset) is not int or not 0 <= offset < 2**63 for offset in before)
            or any(previous.get(key) != current[key] for key in ("containerId", "containerStartedAt", "topicId"))
            or any(start > end for start, end in zip(before, after))):
        return {"status": "inconclusive", "reason": "Kafka topic, container or offset continuity changed"}
    advances = [end - start for start, end in zip(before, after)]
    return {"status": "compared", "partitionAdvances": advances, "totalAdvance": sum(advances)}


def capture(session, node, topic, *, port=9092, layout="apache", since=None, record_partition=None, record_limit=20):
    if not isinstance(topic, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,249}", topic) or topic in (".", ".."):
        raise sandbox.SandboxError("invalid_kafka_topic", "provide a literal Kafka topic name")
    if type(port) is not int or not 1 <= port <= 65535 or layout not in _TOOLS:
        raise sandbox.SandboxError("invalid_kafka_listener", "provide an in-container listener port and a supported CLI layout")
    if (type(record_limit) is not int or not 1 <= record_limit <= 100
            or record_partition is not None and (type(record_partition) is not int
                or not 0 <= record_partition < _MAX_PARTITIONS or since is None)):
        raise sandbox.SandboxError("invalid_kafka_partition", "record sampling needs a partition, checkpoint and limit of 1–100")
    if since is not None:
        previous = sandbox._read(_checkpoint(session, since))
        scope = {"sessionId": session.id, "node": node, "topic": topic, "port": port}
        if (not isinstance(previous, dict) or previous.get("checkpointId") != since
                or any(previous.get(key) != value for key, value in scope.items())):
            raise sandbox.SandboxError("invalid_kafka_checkpoint", "select a checkpoint for the same session, broker and topic")
    with sandbox._launch_lock(session.directory, timeout=5):
        session = sandbox._session(session.id)
        sandbox._require_idle_data(session)
        manifest = runtime._session(session.directory)
        if (session.state["status"] != "ready" or not manifest or manifest["id"] != session.id
                or manifest.get("attempt", 1) != session.attempt
                or not any(resource["type"] == "compose" and resource["node"] == node
                           for resource in manifest["resources"])):
            raise sandbox.SandboxError("kafka_broker_unavailable", "select a Compose broker in this ready sandbox")
        runtime._verify_session_engine(manifest)
        ids = runtime._containers("io.injector.session=" + session.id, "io.injector.node=" + node)
        containers = list(runtime._podman_inspect(ids))
        if len(containers) != 1 or not containers[0]["State"]["Running"]:
            raise sandbox.SandboxError("kafka_broker_unavailable", "expected one running container for the selected broker")
        container = containers[0]
        identifier = container["Id"]
        started = container["State"]["StartedAt"]
        topic_id, offsets = _read_topic(identifier, topic, port, layout)
        checkpoint = uuid4().hex
        record = {"checkpointId": checkpoint, "sessionId": session.id, "attempt": session.attempt, "node": node,
                  "topic": topic, "port": port, "containerId": identifier, "containerStartedAt": started,
                  "topicId": topic_id, "offsets": offsets}
        if since is not None:
            record["comparison"] = {"since": since, **_compare(previous, record)}
        if record_partition is not None:
            if record_partition >= len(offsets):
                raise sandbox.SandboxError("invalid_kafka_partition", "the topic has no partition with that number")
            if record["comparison"]["status"] == "compared":
                record["recordSample"] = _sample_records(identifier, topic, port, layout, record_partition,
                                                         previous["offsets"][record_partition],
                                                         offsets[record_partition], record_limit)
                if _describe(identifier, topic, port, layout) != (topic_id, len(offsets)):
                    raise sandbox.SandboxError("kafka_metadata_changed", "the topic changed during the record sample")
        remaining = next(runtime._podman_inspect([identifier]), None)
        state = remaining["State"] if remaining else {}
        if not state.get("Running") or state.get("StartedAt") != started:
            raise sandbox.SandboxError("kafka_broker_unavailable", "the broker restarted during the checkpoint read")
        path = _checkpoint(session, checkpoint)
        path.parent.mkdir(exist_ok=True)
        sandbox._write(path, record)
    return {"status": "captured", **record}
