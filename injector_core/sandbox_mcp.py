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
                      variants: list[str] | None = None) -> dict[str, Any]:
        """Prepare a session in the configured registry. Reuse request_id for retries."""
        return mcp_launch("start", scope, target=target, profile=profile, request_id=request_id,
                          variant=variants, scenario=scenario)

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
        """Stop the session's workloads and keep its data and evidence."""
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
