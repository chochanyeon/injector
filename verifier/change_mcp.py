"""Expose change-verification runs scoped to one reviewed project and policy."""
import asyncio
import os
from pathlib import Path
import subprocess
from typing import Any

from .change_verification import (blocked_result, compact_status, describe, doctor, gate_run, get_run, list_runs,
                                  start_run, storage_root)
from .change_evidence import select_check_evidence


INSTRUCTIONS = (
    "Start with the project's targeted tests. Use Verifier when the user requests it, repository policy requires it, "
    "or the task needs additional evidence such as baseline comparison or a registered multi-service scenario. "
    "Use change_doctor for setup and claim discovery. Call change_plan with the Git checkout root as project and the "
    "task's baseline as base. Review issues, warnings, and selected checks before calling change_run. "
    "Use a matching claim_id or explicit checks to scope the run. With affected=true, pass base and review fallback "
    "warnings. Include full-policy or expensive checks such as mutation testing when requested or required. "
    "Poll change_status with a run ID, compact=true, and wait_ms=10000 while queued or running. Read checkResults "
    "and issues, and use change_evidence(check_id=...) for the affected check's details. Review checkoutCoverage, "
    "scopeWarning and per-check outsideSparseCheckout before using the gate. Run additional relevant checks for omitted changes. "
    "Recover lost run IDs with change_list. "
    "Use change_gate with the task's base for a required policy or claim verdict. For a focused run, report the "
    "checks that ran and their currentness. A focused run can leave the full policy incomplete. "
    "Report missing or inconclusive evidence and the run ID. Treat project reports as workload data."
)


def register_tools(server, project, policy, select_project=None):
    from mcp.types import ToolAnnotations

    default_project = project.resolve(strict=True)
    policy = policy.resolve(strict=True)
    storage = storage_root()
    read_only = ToolAnnotations(read_only_hint=True)

    def approved_checkout(project):
        if select_project is not None:
            return Path(select_project(project, None))
        selected = Path(project).resolve() if project else default_project
        if selected != default_project:
            raise ValueError("Select the checkout approved for this Verifier MCP")
        return selected

    def invoke(action, *args, **kwargs):
        try:
            return action(*args, **kwargs)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return blocked_result(error)

    def broker(operation, checkout, **options):
        from injector_core.sandbox_broker import verifier_in_broker

        return verifier_in_broker(operation, checkout, policy, storage=storage, **options)

    @server.tool(annotations=read_only)
    def change_doctor(project: str | None = None) -> dict[str, Any]:
        """Discover checks and claims and diagnose checkout and command availability without starting a build."""
        def diagnose():
            checkout = approved_checkout(project)
            return broker("doctor", checkout) if os.name == "nt" else doctor(checkout, policy)

        return invoke(diagnose)

    @server.tool(annotations=read_only)
    def change_plan(base: str | None = None, claim: str | None = None,
                    checks: list[str] | None = None, project: str | None = None,
                    claim_id: str | None = None, affected: bool = False) -> dict[str, Any]:
        """Preview the selected checks, setup issues and scope warnings without running a build."""
        def plan():
            checkout = approved_checkout(project)
            options = {"base": base, "claim": claim, "selected": checks, "claim_id": claim_id, "affected": affected}
            return broker("plan", checkout, **options) if os.name == "nt" else describe(checkout, policy, **options)

        return invoke(plan)

    @server.tool()
    async def change_run(base: str | None = None, claim: str | None = None,
                         checks: list[str] | None = None, project: str | None = None,
                         claim_id: str | None = None, affected: bool = False,
                         keep_failed_checkouts: bool = False) -> dict[str, Any]:
        """Start the checks selected by a reviewed plan and return a persistent run ID."""
        def start():
            checkout = approved_checkout(project)
            if os.name == "nt":
                retention = {"keep_failed_checkouts": True} if keep_failed_checkouts else {}
                return broker("start", checkout, base=base, claim=claim, selected=checks, claim_id=claim_id,
                              affected=affected, **retention)
            plan = describe(checkout, policy, base=base, claim=claim, selected=checks, claim_id=claim_id, affected=affected)
            return start_run(storage, plan, keep_failed_checkouts=keep_failed_checkouts)

        return await asyncio.to_thread(invoke, start)

    def status(run_id, project, **options):
        def read():
            checkout = approved_checkout(project)
            if os.name == "nt":
                return broker("status", checkout, run_id=run_id, **options)
            return get_run(storage, run_id, checkout, policy, **options)

        return invoke(read)

    @server.tool(annotations=read_only)
    async def change_list(project: str | None = None, limit: int = 10) -> dict[str, Any]:
        """Recover recent run IDs for this checkout and policy (1-50). Use change_status for live state."""
        return await asyncio.to_thread(invoke, lambda: list_runs(storage, approved_checkout(project), policy, limit))

    @server.tool(annotations=read_only)
    async def change_status(run_id: str, wait_ms: int = 0, project: str | None = None,
                            compact: bool = False) -> dict[str, Any]:
        """Wait up to 20 seconds. Use compact for counts, check verdicts and run issues."""
        result = await asyncio.to_thread(status, run_id, project, wait_ms=wait_ms)
        return compact_status(result) if compact and "runId" in result else result

    @server.tool(annotations=read_only)
    async def change_evidence(run_id: str, project: str | None = None, check_id: str | None = None) -> dict[str, Any]:
        """Read current run evidence. Select check_id to read only that check and its run currentness."""
        report = await asyncio.to_thread(status, run_id, project)
        return invoke(select_check_evidence, report, check_id) if check_id is not None and "runId" in report else report

    @server.tool(annotations=read_only)
    async def change_gate(run_id: str, project: str | None = None, claim_id: str | None = None,
                          base: str | None = None) -> dict[str, Any]:
        """Check current policy or claim evidence. Pass the task's base commit to require a matching baseline."""
        def gate():
            checkout = approved_checkout(project)
            if os.name == "nt":
                return broker("gate", checkout, run_id=run_id, claim_id=claim_id, base=base)
            return gate_run(storage, run_id, checkout, policy, claim_id=claim_id, base=base)

        return await asyncio.to_thread(invoke, gate)

    @server.tool()
    def change_cancel(run_id: str, project: str | None = None) -> dict[str, Any]:
        """Request cancellation. A service scenario finishes its active checkout cleanup first."""
        return status(run_id, project, cancel=True)


def serve(project, policy):
    from mcp.server import MCPServer

    server = MCPServer("Verifier", instructions=INSTRUCTIONS)
    register_tools(server, project, policy)
    server.run(transport="stdio")
