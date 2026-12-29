"""Local stdio adapter restricted to an operator-configured registry and checkout."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from . import sandbox_broker
from .process_identity import record_process
from .registry import registry_path, source_project
from .sandbox import SandboxError, _session, dispatch, scope_id
from .sandbox_broker import mcp_launch
from .sandbox_diagnostics import _diagnostic


_ADAPTER_DIGEST = sandbox_broker._source_digest()
_STATE_READS = {"status", "list", "doctor"}


def _read_checkout(operation, scope, options):
    """Use a new interpreter only for approved state reads when the adapter has drifted."""
    if operation not in _STATE_READS:
        raise SandboxError("refresh_adapter", "Reconnect the Injector MCP adapter.")
    code = ("import json,sys; from injector_core.sandbox import dispatch; "
            "op,scope,kwargs=json.load(sys.stdin); "
            "print(json.dumps(dispatch(op,scope=scope,**kwargs)))")
    try:
        child = subprocess.run([sys.executable, "-B", "-c", code], cwd=sandbox_broker.ROOT,
                               input=json.dumps([operation, scope, options]).encode(), capture_output=True,
                               timeout=45, check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        return json.loads(child.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SandboxError("refresh_adapter", "Reconnect the Injector MCP adapter to read current session state.") from None


def _control_plane(adapter, result, scope, requested):
    broker = result.get("broker") or sandbox_broker.broker_health()
    current = broker.get("checkoutSourceDigest") or sandbox_broker._source_digest()
    stale = adapter["sourceDigest"] != current if adapter["sourceDigest"] and current else None
    plane = {"adapter": {**adapter, "stale": stale}, "checkoutSourceDigest": current,
             "broker": {key: broker[key] for key in ("status", "pid", "startedAt", "stale", "refreshCommand")
                        if key in broker}, "warnings": []}
    if stale:
        plane["warnings"].append("stale_adapter")
        plane["adapter"]["nextAction"] = "Reconnect the Injector MCP server in the client."
    if broker.get("stale"):
        plane["warnings"].append("stale_broker")
    if broker.get("status") == "unreachable":
        plane["warnings"].append("broker_unreachable")
    if scope:
        plane["scopeId"] = scope_id(scope)
    if (result.get("error", {}).get("code") == "unknown_session"
            or result.get("sessionIdentity", {}).get("scopeId") not in (None, plane.get("scopeId"))):
        plane["warnings"].append("session_scope_mismatch")
    if result.get("status") != "error" and (session_id := result.get("sessionId")) and scope:
        try:
            live = _session(session_id, scope)
            if (requested and session_id != requested) or result.get("attempt", live.attempt) != live.attempt:
                plane["warnings"].append("session_identity_changed")
            plane["session"] = {"sessionId": session_id, "attempt": live.attempt}
            processes = result.get("sessionIdentity", {}).get("processes", [])
            if any(item.get("state") == "identity_changed" for item in processes):
                plane["warnings"].append("process_identity_changed")
        except (OSError, ValueError):
            plane["warnings"].append("session_scope_mismatch")
    plane["consistent"] = False if plane["warnings"] else (True if stale is not None else None)
    return plane


def _paths(entries):
    return [str(Path(path).resolve(strict=True)) for path in ([entries] if isinstance(entries, str) else entries or [])]


def create_server(registry, project=None, scenario=None, baseline=None, project_root=None, change_policy=None,
                  default_scenario=None, default_baseline=None):
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    root = source_project(project, registry=registry)
    registry_scope = {"registry": str(registry_path(root, registry))}
    project_roots = [Path(path) for path in _paths(project_root)]
    if not root.is_dir() or any(not path.is_dir() for path in project_roots):
        raise SandboxError("project_path", "the default project and approved project roots must be directories")
    approved = _paths(scenario)
    baselines = _paths(baseline)
    if default_scenario is not None:
        default_scenario = str(Path(default_scenario).resolve(strict=True))
        if default_scenario not in approved:
            raise SandboxError("scenario_not_approved", "the default scenario must be in the approved list")
    if default_baseline is not None:
        default_baseline = str(Path(default_baseline).resolve(strict=True))
        if default_baseline not in baselines:
            raise SandboxError("baseline_not_approved", "the default baseline must be in the approved list")
    change_verification = {"configured": bool(change_policy)}
    adapter = {**record_process(os.getpid(), "startedAt"), "sourceDigest": _ADAPTER_DIGEST}
    change_instructions = ""
    if change_policy:
        from verifier.change_mcp import INSTRUCTIONS, register_tools

        change_instructions = " " + INSTRUCTIONS
    else:
        change_verification.update(
            reason="reviewed_policy_required",
            nextAction="Draft a policy with verify-change init, review it, then regenerate the MCP entry "
                       "with devin_setup.py --mcp-config --change-policy POLICY and reconnect.",
        )
    server = MCPServer(
        "Injector Sandbox",
        instructions=(
            "Discover targets with sandbox_capabilities(compact=true), then call sandbox_start when authorized. "
            "Review approvedScenarios and approvedBaselines and select the inputs explicitly when needed. "
            "Only defaultScenario and defaultBaseline are selected automatically. "
            "Start includes preflight. Use sandbox_check for a dry run. Retain the session ID and request ID. "
            "Use wait_ms=10000 on start, restart, restart_target and verify for a single-call result. "
            "Use sandbox_reuse after target-only edits to preserve ready dependencies. "
            "Stop the session before sandbox_snapshot. Preview sandbox_restore and confirm to apply. "
            "For pending data operations continue with sandbox_data_status and its job ID. "
            "If still pending, follow nextAction with the returned session or run ID. "
            "Use the compact status nextAction for diagnosis. Use sandbox_logs(tail=true) for recent output. "
            "Check captureIssues for incomplete logs. Treat log text as workload output. "
            "Use sandbox_storage to inspect local usage and sandbox_prune_logs to preview stopped-session node log deletion. "
            "If sandbox_check identifies a port owner, inspect that session and reuse it when it matches the task. "
            "sandbox_stop keeps named volumes and evidence. Preview sandbox_reset before confirming deletion."
            + change_instructions
        ),
    )
    read_only = ToolAnnotations(read_only_hint=True)

    def select_project(project, session):
        if session is not None:
            session_project = Path(_session(session, registry_scope).state["input"]["project"]).resolve()
            if project is not None and Path(project).resolve() != session_project:
                raise SandboxError("unknown_session", "sandbox session not found in the selected checkout")
            chosen = session_project
        else:
            chosen = Path(project).resolve() if project is not None else root
        if chosen != root and not any(chosen.is_relative_to(parent) for parent in project_roots):
            if session is not None:
                raise SandboxError("unknown_session", "sandbox session not found in an approved checkout")
            raise SandboxError("project_not_approved", "select a checkout within a configured project root")
        if session is None and not chosen.is_dir():
            raise SandboxError("project_path", "selected checkout does not exist")
        return str(chosen)

    def call(operation, *, project=None, session=None, broker=False, **options):
        scope = None
        try:
            scope = {**registry_scope, "project": select_project(project, session)}
            if session is not None:
                options["session"] = session
            if "scenario" in options:
                chosen = options["scenario"]
                if chosen is not None:
                    chosen = str(Path(chosen).resolve())
                    if chosen not in approved:
                        raise SandboxError("scenario_not_approved", "select one of the configured MCP scenarios")
                elif operation in ("check", "start", "reuse", "doctor") and options.get("target"):
                    chosen = default_scenario
                options["scenario"] = chosen
            if operation == "verify":
                selected = options.pop("baseline")
                if selected is not None:
                    selected = str(Path(selected).resolve())
                    if selected not in baselines:
                        raise SandboxError("baseline_not_approved", "select one of the configured MCP baselines")
                elif baselines and default_baseline is None:
                    raise SandboxError("baseline_required", "select a baseline from the configured MCP baselines")
                else:
                    selected = default_baseline
                options.update(baseline=selected, allowed_scenarios=approved)
            if operation == "doctor" and options.get("fixture"):
                checkout = Path(scope["project"])
                for fixture in options["fixture"]:
                    if not (checkout / fixture).resolve().is_relative_to(checkout):
                        raise SandboxError("fixture_not_approved", "select fixtures inside the approved checkout")
            host_check = operation == "doctor" and any(
                options.get(key) for key in ("target", "host", "java_min", "port", "fixture"))
            read = operation in _STATE_READS and not host_check
            if read and _ADAPTER_DIGEST != sandbox_broker._source_digest():
                result = _read_checkout(operation, scope, options)
            else:
                result = (mcp_launch if broker and not read else dispatch)(operation, scope=scope, **options)
        except (OSError, ValueError) as error:
            result = {"schemaVersion": 1, "operation": operation, "status": "error", "error": _diagnostic(error, "scope_error")}
        result["controlPlane"] = _control_plane(adapter, result, scope, session)
        return result

    @server.tool(annotations=read_only)
    def sandbox_capabilities(project: str | None = None, target: str | None = None,
                             profile: str | None = None, variants: list[str] | None = None,
                             compact: bool = False) -> dict[str, Any]:
        """Discover profiles, targets and approved inputs. Use compact=true for a short reply. Add a target for its expanded plan."""
        result = call("capabilities", project=project, target=target, profile=profile, variant=variants, compact=compact)
        if result.get("status") == "ready":
            result.update(approvedProjectRoots=[str(path) for path in project_roots], approvedScenarios=approved,
                          approvedBaselines=baselines, defaultScenario=default_scenario, defaultBaseline=default_baseline)
        result["changeVerification"] = change_verification
        return result

    @server.tool()
    def sandbox_check(target: str, profile: str | None = None,
                      variants: list[str] | None = None, scenario: str | None = None,
                      project: str | None = None, spring_sources: list[str] | None = None,
                      spring_vdcs: list[str] | None = None) -> dict[str, Any]:
        """Check launch requirements. Set spring_vdcs to VDC_KR and VDC_GLOBAL for strict springVdcChecks. Read springConfig for current imports and @Value, snapshotCapability for Compose warnings."""
        return call("check", project=project, scenario=scenario, broker=True, target=target, profile=profile,
                    variant=variants, **({"spring_source": spring_sources} if spring_sources else {}),
                    **({"spring_vdc": spring_vdcs} if spring_vdcs is not None else {}))

    @server.tool(annotations=read_only)
    def sandbox_spring_values(sources: list[str], project: str | None = None,
                              inventory: bool = False) -> dict[str, Any]:
        """Find literal Spring @Value keys. Set inventory to classify VDC_KR defaults and mandatory references."""
        return call("spring-values", project=project, spring_source=sources, inventory=inventory)

    @server.tool()
    async def sandbox_start(target: str, profile: str | None = None, request_id: str | None = None,
                            variants: list[str] | None = None, retry: bool = False, scenario: str | None = None,
                            project: str | None = None, wait_ms: int = 0, jobs: int | None = None) -> dict[str, Any]:
        """Start with optional NODE=VARIANT overrides. Jobs default to 4 (1–16). Wait up to 20000 ms for compact status."""
        return await asyncio.to_thread(call, "start", project=project, scenario=scenario, broker=True, target=target,
                                       profile=profile, request_id=request_id, variant=variants, retry=retry, wait_ms=wait_ms, jobs=jobs)

    @server.tool()
    async def sandbox_reuse(target: str, profile: str | None = None, variants: list[str] | None = None,
                            scenario: str | None = None, project: str | None = None, wait_ms: int = 0,
                            jobs: int | None = None, node: str | None = None) -> dict[str, Any]:
        """Refresh the target or selected group member. A cold launch starts the full selection."""
        return await asyncio.to_thread(call, "reuse", project=project, scenario=scenario, broker=True, target=target,
                                       profile=profile, variant=variants, wait_ms=wait_ms, jobs=jobs, node=node)

    @server.tool()
    async def sandbox_restart(session: str, scenario: str | None = None, wait_ms: int = 0, jobs: int | None = None) -> dict[str, Any]:
        """Restart and preserve named volumes, scratch and evidence. Wait 1–20000 ms for compact status."""
        return await asyncio.to_thread(call, "restart", scenario=scenario, broker=True, session=session, wait_ms=wait_ms, jobs=jobs)

    @server.tool()
    async def sandbox_restart_target(session: str, scenario: str | None = None, wait_ms: int = 0,
                                     node: str | None = None, variants: list[str] | None = None) -> dict[str, Any]:
        """Restart the target or one group member. Set node for a member and variants to override its NODE=VARIANT."""
        return await asyncio.to_thread(call, "restart-target", scenario=scenario, broker=True, session=session, wait_ms=wait_ms,
                                       **({"node": node} if node is not None else {}),
                                       **({"variant": variants} if variants else {}))

    @server.tool()
    def sandbox_cancel(session: str) -> dict[str, Any]:
        """Request rollback of a queued or starting sandbox attempt and poll status until cancelled."""
        return call("cancel", session=session)

    @server.tool(annotations=read_only)
    def sandbox_list(project: str | None = None, include_archived: bool = False) -> dict[str, Any]:
        """List the sandbox sessions and resources for this configured registry and checkout."""
        return call("list", project=project, broker=True, **({"include_archived": True} if include_archived else {}))

    @server.tool(annotations=read_only)
    def sandbox_doctor(session: str | None = None, project: str | None = None, host: bool = False,
                       java_min: int | None = None, ports: list[str] | None = None, target: str | None = None,
                       profile: str | None = None, variants: list[str] | None = None,
                       scenario: str | None = None, fixtures: list[str] | None = None) -> dict[str, Any]:
        """Diagnose sessions, or use host=true for Java, Podman, and tcp:PORT or udp:PORT checks. Select a target for preflight."""
        result = call("doctor", project=project, broker=True, session=session, host=host, java_min=java_min, port=ports,
                      target=target, profile=profile, variant=variants, scenario=scenario, fixture=fixtures)
        result["changeVerification"] = change_verification
        return result

    @server.tool(annotations=read_only)
    async def sandbox_status(session: str, wait_ms: int = 0, compact: bool = False) -> dict[str, Any]:
        """Wait up to 20 seconds. Use compact=true for progress, target endpoints, diagnostics and the next action."""
        return await asyncio.to_thread(call, "status", session=session, wait_ms=wait_ms, compact=compact)

    @server.tool(annotations=read_only)
    async def sandbox_logs(session: str, node: str | None = None, cursor: str | dict[str, Any] | None = None,
                           limit: int = 100, wait_ms: int = 0, tail: bool = False, contains: str | None = None) -> dict[str, Any]:
        """Search retained masked lines with case-insensitive literal contains. Use tail=true for recent output. Resume with the same filter, cursor and tail=false."""
        if isinstance(cursor, dict):
            cursor = json.dumps(cursor)
        return await asyncio.to_thread(call, "logs", session=session, node=node, cursor=cursor,
                                       limit=limit, wait_ms=wait_ms, tail=tail, contains=contains)

    @server.tool(annotations=read_only)
    async def sandbox_storage(session: str | None = None, project: str | None = None, limit: int = 20) -> dict[str, Any]:
        """Measure local session file usage by category within the approved checkout. Podman VM storage is separate."""
        return await asyncio.to_thread(call, "storage", session=session, project=project, limit=limit)

    @server.tool()
    async def sandbox_prune_logs(session: str, confirm: bool = False, token: str | None = None) -> dict[str, Any]:
        """Preview node log deletion for a stopped or reset session. Apply only with confirm=true and its previewToken. Old cursors expire."""
        return await asyncio.to_thread(call, "prune-logs", session=session, confirm=confirm, token=token)

    @server.tool()
    async def sandbox_verify(session: str, scenario: str | None = None, request_id: str | None = None,
                             baseline: str | None = None, wait_ms: int = 0) -> dict[str, Any]:
        """Verify an approved scenario. Wait 1–20000 ms or follow nextAction. Require PASS and intact evidenceStatus."""
        return await asyncio.to_thread(call, "verify", scenario=scenario, session=session, baseline=baseline,
                                       request_id=request_id, wait_ms=wait_ms)

    @server.tool(annotations=read_only)
    async def sandbox_verifications(session: str, run: str | None = None, wait_ms: int = 0) -> dict[str, Any]:
        """Read history or wait up to 20000 ms for one run. Only use verdict with intact evidenceStatus. Rerun unverified or invalid evidence with a new request ID."""
        return await asyncio.to_thread(call, "verifications", session=session, run=run, wait_ms=wait_ms)

    @server.tool(annotations=read_only)
    async def sandbox_record_status(session: str, recording: str | None = None) -> dict[str, Any]:
        """Read the recording URL, request count, skipped requests or finished suite location."""
        return await asyncio.to_thread(call, "record-status", session=session, recording=recording)

    @server.tool()
    async def sandbox_record_start(session: str, node: str | None = None, endpoint: str = "http",
                                   seconds: int = 300, limit: int = 16, include_json: bool = False,
                                   query_keys: list[str] | None = None, response_fields: list[str] | None = None,
                                   origin: str | None = None, sequence: bool = False,
                                   headers: list[str] | None = None) -> dict[str, Any]:
        """Record test traffic. Use sequence for ordered replay and headers for selected business values like x-vdc."""
        return await asyncio.to_thread(call, "record-start", session=session, node=node, endpoint=endpoint,
                                       seconds=seconds, limit=limit, include_json=include_json,
                                       query_key=query_keys, response_field=response_fields, origin=origin,
                                       sequence=sequence, header=headers)

    @server.tool()
    async def sandbox_record_stop(session: str, recording: str, wait_ms: int = 10000) -> dict[str, Any]:
        """Close the live recorder and return draft file locations. Review before replaying writes."""
        return await asyncio.to_thread(call, "record-stop", session=session, recording=recording, wait_ms=wait_ms)

    @server.tool(annotations=read_only)
    async def sandbox_scenario_draft(session: str, run: str, name: str | None = None) -> dict[str, Any]:
        """Draft response expectations from an intact recorded HTTP run. Review them before rerunning."""
        return await asyncio.to_thread(call, "scenario-draft", session=session, run=run, name=name)

    @server.tool()
    async def sandbox_kafka_offsets(session: str, node: str, topic: str, port: int = 9092,
                                    layout: str = "apache", since: str | None = None,
                                    record_partition: int | None = None, record_limit: int = 20) -> dict[str, Any]:
        """Compare Kafka checkpoints. Set record_partition with since to sample committed record offsets."""
        return await asyncio.to_thread(call, "kafka-offsets", session=session, broker=True, node=node, topic=topic,
                                       port=port, layout=layout, since=since, record_partition=record_partition,
                                       record_limit=record_limit)

    @server.tool()
    async def sandbox_stop(session: str, abandon: bool = False, wait_ms: int = 10000,
                           request_id: str | None = None) -> dict[str, Any]:
        """Stop workloads with a durable job. Follow nextAction while pending, or archive with abandon=true."""
        return await asyncio.to_thread(call, "stop", session=session, abandon=abandon, broker=not abandon,
                                       wait_ms=wait_ms, request_id=request_id)

    @server.tool()
    async def sandbox_reset(session: str, confirm: bool = False, preview: bool | None = None,
                            wait_ms: int = 10000, request_id: str | None = None) -> dict[str, Any]:
        """Preview session-owned state by default. Confirm to start a durable reset and follow nextAction."""
        return await asyncio.to_thread(call, "reset", session=session, confirm=confirm, preview=preview,
                                       broker=confirm, wait_ms=wait_ms, request_id=request_id)

    @server.tool()
    async def sandbox_snapshot(session: str, name: str | None = None, wait_ms: int = 10000,
                               request_id: str | None = None) -> dict[str, Any]:
        """Capture named volumes and scratch of a stopped session. Follow the job ID while pending."""
        return await asyncio.to_thread(call, "snapshot", session=session, name=name, broker=True,
                                       wait_ms=wait_ms, request_id=request_id)

    @server.tool(annotations=read_only)
    def sandbox_snapshots(session: str) -> dict[str, Any]:
        """List saved snapshots and any pending restore for the selected session."""
        return call("snapshots", session=session)

    @server.tool()
    async def sandbox_restore(session: str, snapshot: str, confirm: bool = False, wait_ms: int = 10000,
                              request_id: str | None = None) -> dict[str, Any]:
        """Preview a restore. Confirm to submit a durable restore with a recovery snapshot."""
        return await asyncio.to_thread(call, "restore", session=session, snapshot=snapshot, confirm=confirm, broker=True,
                                       wait_ms=wait_ms, request_id=request_id)

    @server.tool()
    async def sandbox_snapshot_delete(session: str, snapshot: str, confirm: bool = False, wait_ms: int = 10000,
                                      request_id: str | None = None) -> dict[str, Any]:
        """Preview deleting a saved snapshot. Confirm to remove its data."""
        return await asyncio.to_thread(call, "snapshot-delete", session=session, snapshot=snapshot, confirm=confirm,
                                       wait_ms=wait_ms, request_id=request_id, broker=confirm)

    @server.tool(annotations=read_only)
    async def sandbox_data_status(session: str, job: str | None = None, wait_ms: int = 0) -> dict[str, Any]:
        """Wait by job ID across reconnects. A result with attempt different from currentAttempt is historical."""
        return await asyncio.to_thread(call, "data-status", session=session, job=job, wait_ms=wait_ms)

    if change_policy:
        register_tools(server, root, Path(change_policy), select_project=select_project)
    return server


def argument_parser():
    parser = argparse.ArgumentParser(prog="injector.py sandbox mcp")
    parser.add_argument("--registry", required=True)
    parser.add_argument("--project")
    parser.add_argument("--project-root", action="append")
    parser.add_argument("--scenario", action="append")
    parser.add_argument("--baseline", action="append")
    parser.add_argument("--default-scenario", default=argparse.SUPPRESS, help="Select an approved scenario for launches")
    parser.add_argument("--default-baseline", default=argparse.SUPPRESS, help="Select an approved baseline for verification")
    parser.add_argument("--change-policy", default=argparse.SUPPRESS,
                        help="Reviewed policy for change verification in approved checkouts")
    return parser


def main(argv):
    parser = argument_parser()
    args = parser.parse_args(argv)
    try:
        server = create_server(**vars(args))
    except ImportError:
        parser.exit(2, "Install requirements-mcp.txt with Python 3.11 or later.\n")
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    server.run(transport="stdio")
