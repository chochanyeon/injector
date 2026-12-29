"""Build structured sandbox diagnostics and compact status responses."""
from collections import deque

from .runtime import ExecutionRequirementError


STARTING = ("queued", "starting")
PENDING_RUN = ("queued", "running")
REMEDIATIONS = {
    "project_path": "Select an existing checkout and verify the working directory.",
    "invalid_plan": "Review the registry, schema version, profile, target and selected variants.",
    "unmanaged_external": "Select an owned process, Compose, alias or group variant.",
    "missing_environment": "Supply the named variable to the same shell or broker that will launch.",
    "executable_unavailable": "Install the tool or use a correct executable path in the selected checkout.",
    "java_executable_required": "Use a direct Java executable for a process that declares javaMajor.",
    "java_version_unavailable": "Check that the selected executable can report its Java version.",
    "java_version_mismatch": "Select a Java executable that matches the declared javaMajor.",
    "launch_artifact_missing": "Build the selected checkout and check the JAR path.",
    "launch_script_missing": "Check the entry file and workingDirectory relative to the selected checkout.",
    "gradle_wrapper_missing": "Check the Gradle build root and restore its wrapper JAR and properties in this checkout.",
    "gradle_build_failed": "Read this node's logs and check its bootJar task and Gradle dependencies.",
    "gradle_build_timeout": "Read this node's logs and review the declared Gradle build timeout.",
    "fixture_path": "Restore the declared fixture or correct its path in the selected checkout.",
    "spring_config_preflight": "Inspect springConfig for the selected node and check its source roots, active profile, import paths and settings.",
    "compose_configuration": "Check the Podman Compose provider and the declared service configuration.",
    "compose_start_failed": "Inspect the Compose error and the session's owned resources before retrying.",
    "readiness_failed": "Read this node's latest logs and verify its readiness endpoint and startup timeout.",
    "node_launch_failed": "Read the affected node's logs and worker diagnostics before retrying.",
    "rollback_failed": "Inspect the affected node and ownership records, then stop the session to finish rollback.",
    "compose_ownership": "Use project-owned resources and read-only host bind mounts.",
    "port_in_use": "Inspect any attributed sandbox and reuse it when it matches the task. Otherwise select another port.",
    "duplicate_host_port": "Assign separate ports to the managed nodes.",
    "dependency_settings_changed": "Use a full restart to apply changed dependency settings.",
    "dependency_environment_changed": "Use the original inherited environment or perform a full restart.",
    "reuse_metadata_missing": "Use a full restart to record the dependency configuration for reuse.",
    "dependencies_not_ready": "Inspect dependency health and use a full restart if required.",
    "reuse_ambiguous": "Select one of the returned session IDs and restart its target explicitly.",
    "snapshot_requires_stop": "Stop the sandbox and wait for workloads to exit before changing saved data.",
    "snapshot_integrity": "Use an intact snapshot from sandbox_snapshots.",
    "snapshot_volume_ownership": "Mount each persistent destination as a project-owned named local volume.",
    "snapshot_staging_failed": "Check free disk space and access to the managed storage directory before retrying.",
    "snapshot_helper_failed": "Check access to the BusyBox helper image or configure INJECTOR_SNAPSHOT_HELPER_IMAGE in the launch environment.",
    "restore_pending": "Read sandbox_snapshots and complete the pending restore or restore its recovery snapshot.",
    "data_operation_busy": "Wait for the current data job with sandbox_data_status.",
    "data_request_stale": "Check sandbox_status and use a fresh request ID only if this attempt still needs the operation.",
    "cleanup_pending": "Inspect ownership with sandbox_doctor and finish cleanup before launching a new attempt.",
    "log_prune_requires_stop": "Stop the session and wait for its worker to exit before previewing log deletion.",
    "log_prune_preview_changed": "Preview the current node logs with sandbox_prune_logs before confirming with its token.",
    "invalid_storage_limit": "Select a storage result limit from 1 to 100.",
    "log_artifact_invalid": "Inspect the session log directory and restore ordinary log files before pruning.",
    "invalid_cursor": "Read logs again without the stale cursor, keeping the intended node and filter.",
    "data_worker_start": "Inspect the data worker log and submit a new operation if recovery is required.",
    "invalid_wait": "Use wait_ms between 0 and 20000. Verification waits also need a run ID.",
    "scenario_rewire_required": "Restart the target with the intended HTTP observation scenario.",
    "verification_evidence_invalid": "Review the recorded verdict and repeat verification with a new request ID.",
    "scenario_draft_unavailable": "Select an intact verification run with a complete HTTP observation.",
    "recording_unavailable": "Start a ready process or Compose app, or restart a session launched before recorder support.",
    "recording_active": "Read sandbox_record_status and finish the current recording with its recordingId.",
    "kafka_broker_unavailable": "Check sandbox status and select a running, session-owned Compose broker.",
    "kafka_query_failed": "Check the tool layout, plaintext listener inside the container and existing topic.",
    "invalid_kafka_checkpoint": "Capture a checkpoint for this session, broker, listener and topic.",
    "verification_request_invalid": "Inspect the saved request and repeat verification with a new request ID.",
    "broker_unavailable": "Read the broker diagnostic log and refresh the broker from the intended shell.",
    "invalid_session_record": "Inspect status.json and the worker log. Restore the saved state before retrying.",
    "invalid_manifest": "Reconcile session.json with the running workloads before restoring the ownership record.",
}


def _diagnostic(error, default):
    result = {"code": getattr(error, "code", default), "message": str(error)}
    if getattr(error, "volumes", None) is not None:
        result["volumes"] = error.volumes
    if getattr(error, "data_job", None):
        result.update(jobId=error.data_job, sessionId=error.session_id)
    if isinstance(error, ExecutionRequirementError):
        if error.node is not None:
            result["node"] = error.node
        if error.port is not None:
            result["port"] = error.port
        if error.transport is not None:
            result.update(address=error.address, transport=error.transport)
        if ownership := getattr(error, "port_ownership", None):
            result["portOwnership"] = ownership
    if result["code"] in REMEDIATIONS:
        result["remediation"] = REMEDIATIONS[result["code"]]
    return result


def _dependency_path(nodes, target, focus):
    parents = {target: None}
    queue = deque([target])
    while queue:
        node = queue.popleft()
        if node == focus:
            path = []
            while node is not None:
                path.append(node)
                node = parents[node]
            return path[::-1]
        for dependency in nodes.get(node, {}).get("dependencies", []):
            if dependency not in parents:
                parents[dependency] = node
                queue.append(dependency)
    return []


def _compact_status(result):
    keys = ("sessionId", "sessionIdentity", "status", "attempt", "runtimeAttempt", "launchMode", "restartNode", "updatedAt", "waitingForPort",
            "recordedStatus", "archivedAt", "jobs", "restorePending", "restoredSnapshot", "dataJob", "dataJobStatus",
            "dataJobOperation",
            "healthProbeDeferred", "diagnostics", "environmentEvidence", "nextAction")
    summary = {key: result[key] for key in keys if key in result}
    inputs = result["input"]
    summary.update({key: inputs[key] for key in ("registry", "project", "target", "profile", "variants", "scenario")
                    if key in inputs})
    if result.get("scenario"):
        summary["scenario"] = result["scenario"]
    if "variants" in result:
        summary["variants"] = result["variants"]
    if (target_result := result.get("result")) and "profile" in target_result:
        summary["profile"] = target_result["profile"]
    nodes = result["nodes"]
    phases = {}
    active = []
    for node, info in nodes.items():
        phase = info.get("phase", "unknown")
        if not isinstance(phase, str):
            phase = "unknown"
        phases[phase] = phases.get(phase, 0) + 1
        if phase in ("starting", "building", "waiting", "stopping"):
            active.append({"node": node, "phase": phase, "runner": info["runner"]})
    summary["progress"] = {"totalNodes": len(nodes), "phases": phases,
                           "activeNodeCount": len(active), "activeNodes": active[:10]}
    if timings := result.get("startupTimingsMs"):
        ranked = sorted(timings, key=lambda name: sum(timings[name].values()), reverse=True)
        summary["slowestNodes"] = [{"node": name, "totalMs": sum(timings[name].values()),
                                    "phasesMs": timings[name]} for name in ranked[:3]]
    if graph := result.get("runtimeGraph"):
        summary["runtimeNodeCount"] = len(graph["nodes"])
        summary["runtimeNodes"] = graph["order"][:10]
    if endpoints := nodes.get(inputs.get("target"), {}).get("endpoints"):
        summary["targetEndpoints"] = {name: {key: value for key, value in address.items()
                                              if key != "path" or not any(char in value for char in "?#")}
                                      for name, address in endpoints.items()}
    if health := result.get("health"):
        counts = {}
        for observation in health.values():
            state = observation.get("status", "unknown")
            counts[state] = counts.get(state, 0) + 1
        summary["healthCounts"] = counts
        if inputs.get("target") in health:
            summary["targetHealth"] = health[inputs["target"]]
    if event := result.get("lastEvent"):
        summary["lastEvent"] = {key: event[key] for key in ("node", "phase") if key in event}
    if issues := result.get("issues"):
        summary.update(issues=issues[:10], issueCount=len(issues))
    if affected := result.get("affectedNodes"):
        summary.update(affectedNodes=affected[:10], affectedNodeCount=len(affected))
    if verification := result.get("verification"):
        summary["verification"] = {key: verification[key] for key in
                                   ("runId", "attempt", "status", "verdict", "recordedVerdict", "evidenceStatus",
                                    "scenario", "report", "observation", "error")
                                   if key in verification}
    if error := result.get("error"):
        summary["error"] = dict(error)
        if error.get("code") in REMEDIATIONS:
            summary["error"]["remediation"] = REMEDIATIONS[error["code"]]
    arguments = {"session": result["sessionId"]}
    if result.get("dataJobStatus") in ("queued", "running"):
        summary["nextAction"] = {"tool": "sandbox_data_status", "arguments": {
            **arguments, "job": result["dataJob"], "wait_ms": 10000}}
    elif result.get("restorePending") or (result.get("dataJobStatus") == "interrupted" and result["status"] in ("stopped", "reset")):
        summary["nextAction"] = {"tool": "sandbox_snapshots", "arguments": arguments}
    elif result["status"] in (*STARTING, "cancelling"):
        summary["nextAction"] = {"tool": "sandbox_status", "arguments": {**arguments, "wait_ms": 10000, "compact": True}}
    elif result["status"] in ("failed", "degraded", "interrupted", "cleanup_failed"):
        error = result.get("error") or {}
        affected = set(result.get("affectedNodes", ()))
        health = result.get("health", {})
        # Prefer the first failing dependency over aliases reporting its failure.
        failures = (name for name in result.get("order", nodes)
                    if name in affected and health.get(name, {}).get("code") != "dependency_unready")
        node = error.get("node") or next(failures, None) or next(iter(result.get("affectedNodes", ())), None)
        if node in nodes:
            summary["focusNode"] = node
            if path := _dependency_path(nodes, inputs.get("target"), node):
                summary["dependencyPath"] = path
            if node in health:
                summary["focusHealth"] = health[node]
        if error.get("code") in ("dependency_settings_changed", "dependency_environment_changed", "reuse_metadata_missing"):
            summary["nextAction"] = {"tool": "sandbox_restart", "arguments": {**arguments, "wait_ms": 10000}}
        elif error.get("code") == "dependencies_not_ready":
            summary["nextAction"] = {"tool": "sandbox_doctor", "arguments": arguments}
        elif error.get("code") in {"project_path", "launch_script_missing", "launch_artifact_missing", "gradle_wrapper_missing",
                                 "missing_environment", "executable_unavailable", "java_version_mismatch", "compose_configuration",
                                 "port_in_use", "invalid_plan"} and inputs.get("target"):
            preflight = {key: inputs[key] for key in ("project", "target", "profile", "scenario") if inputs.get(key) is not None}
            if result.get("scenario"):
                preflight["scenario"] = result["scenario"]
            preflight["variants"] = [f"{node}={choice}" for node, choice in inputs.get("variants", {}).items()]
            summary["nextAction"] = {"tool": "sandbox_doctor", "arguments": preflight}
        elif node in nodes and nodes[node]["runner"] in ("compose", "process") and error.get("code") != "compose_start_failed":
            summary["nextAction"] = {"tool": "sandbox_logs",
                                     "arguments": {**arguments, "node": node, "tail": True, "limit": 30}}
        else:
            summary["nextAction"] = {"tool": "sandbox_doctor", "arguments": arguments}
    elif result["status"] == "ready" and (verification := summary.get("verification")) and verification.get("status") in PENDING_RUN:
        summary["nextAction"] = {"tool": "sandbox_verifications", "arguments": {
            **arguments, "run": verification["runId"], "wait_ms": 10000}}
    return summary
