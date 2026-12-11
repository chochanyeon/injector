"""Local stdio adapter restricted to an operator-configured registry and checkout."""
import argparse
from pathlib import Path
from typing import Any

from .registry import registry_path, source_project
from .sandbox import dispatch
from .sandbox_broker import mcp_launch


def create_server(registry, project=None, scenario=None, baseline=None):
    from mcp.server import MCPServer

    root = source_project(project, registry=registry)
    scope = {"registry": str(registry_path(root, registry)), "project": str(root)}
    scenario = str(Path(scenario).resolve(strict=True)) if scenario else None
    baseline = str(Path(baseline).resolve(strict=True)) if baseline else None
    server = MCPServer("Injector Sandbox")

    @server.tool()
    def sandbox_capabilities() -> dict[str, Any]:
        """Read the API version and available sandbox operations."""
        return dispatch("capabilities")

    @server.tool()
    def sandbox_check(target: str, profile: str | None = None,
                      variants: list[str] | None = None) -> dict[str, Any]:
        """Check the plan and launch requirements in the broker environment without starting a session."""
        return mcp_launch("check", scope, target=target, profile=profile, variant=variants, scenario=scenario)

    @server.tool()
    def sandbox_start(target: str, profile: str | None = None, request_id: str | None = None,
                      variants: list[str] | None = None, retry: bool = False) -> dict[str, Any]:
        """Admit a start once. Set retry=true with the original request_id to repeat a failed attempt."""
        return mcp_launch("start", scope, target=target, profile=profile, request_id=request_id,
                          variant=variants, scenario=scenario, retry=retry)

    @server.tool()
    def sandbox_restart(session: str) -> dict[str, Any]:
        """Start a new attempt under the same session ID and preserve named volumes, scratch and evidence."""
        return mcp_launch("restart", scope, session=session)

    @server.tool()
    def sandbox_restart_target(session: str) -> dict[str, Any]:
        """Replace the managed target while retaining its running dependencies."""
        return mcp_launch("restart-target", scope, session=session)

    @server.tool()
    def sandbox_cancel(session: str) -> dict[str, Any]:
        """Request rollback of a queued or starting sandbox attempt and poll status until cancelled."""
        return dispatch("cancel", scope=scope, session=session)

    @server.tool()
    def sandbox_list() -> dict[str, Any]:
        """List the sandbox sessions and resources for this configured registry and checkout."""
        return mcp_launch("list", scope)

    @server.tool()
    def sandbox_doctor(session: str | None = None) -> dict[str, Any]:
        """Compare sandbox and legacy prepare records with actual processes, containers and listeners."""
        return mcp_launch("doctor", scope, session=session)

    @server.tool()
    def sandbox_status(session: str) -> dict[str, Any]:
        """Read startup progress, readiness and any verification report."""
        return dispatch("status", scope=scope, session=session)

    @server.tool()
    def sandbox_logs(session: str, node: str | None = None, cursor: str | None = None,
                     limit: int = 100, wait_ms: int = 0) -> dict[str, Any]:
        """Read bounded application output. Continue with the returned cursor."""
        return dispatch("logs", scope=scope, session=session, node=node, cursor=cursor, limit=limit, wait_ms=wait_ms)

    @server.tool()
    def sandbox_verify(session: str) -> dict[str, Any]:
        """Run the configured scenario once and report progress through sandbox_status."""
        return dispatch("verify", scope=scope, session=session, baseline=baseline)

    @server.tool()
    def sandbox_stop(session: str) -> dict[str, Any]:
        """Remove workloads while preserving named volumes, process scratch and evidence."""
        return dispatch("stop", scope=scope, session=session)

    @server.tool()
    def sandbox_reset(session: str, preview: bool = True) -> dict[str, Any]:
        """Inspect or remove session-owned state. Use preview=false to apply."""
        return dispatch("reset", scope=scope, session=session, preview=preview)

    return server


def main(argv):
    parser = argparse.ArgumentParser(prog="injector.py sandbox mcp")
    parser.add_argument("--registry", required=True)
    parser.add_argument("--project")
    parser.add_argument("--scenario")
    parser.add_argument("--baseline")
    args = parser.parse_args(argv)
    try:
        server = create_server(**vars(args))
    except ImportError:
        parser.exit(2, "Install requirements-mcp.txt with Python 3.11 or later.\n")
    server.run(transport="stdio")
