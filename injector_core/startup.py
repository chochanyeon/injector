"""Bounded dependency scheduling for sandbox launches."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from heapq import heappop, heappush
from threading import Event


class LaunchAborted(Exception):
    """A sibling launch failed."""


def launch_graph(prepared, launch, cancel, jobs):
    """Admit ready nodes in plan order and drain all workers before rollback."""
    if jobs == 1:
        for item in prepared:
            launch(item, cancel)
        return
    remaining = {item[0]: item for item in prepared}
    ranks = {node: index for index, node in enumerate(remaining)}
    followers = {node: [] for node in remaining}
    pending = {}
    ready = []
    for node, item in remaining.items():
        dependencies = set(item[1]["dependencies"]) & remaining.keys()
        pending[node] = len(dependencies)
        for dependency in dependencies:
            followers[dependency].append(node)
        if not dependencies:
            heappush(ready, (ranks[node], node))
    active = {}
    aborted = Event()

    def check():
        if aborted.is_set():
            raise LaunchAborted()
        cancel()

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        try:
            while remaining or active:
                check()
                while ready and len(active) < jobs:
                    _, node = heappop(ready)
                    active[pool.submit(launch, remaining.pop(node), check)] = node
                if not active:
                    raise RuntimeError("dependency scheduler has no runnable nodes")
                done, _ = wait(active, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    node = active.pop(future)
                    future.result()
                    for dependent in followers[node]:
                        pending[dependent] -= 1
                        if pending[dependent] == 0:
                            heappush(ready, (ranks[dependent], dependent))
        finally:
            aborted.set()
            # The executor joins active launches before the caller removes any owned resources.


def mutation_keys(prepared, compose_configs):
    """Identify mutations that can share a network, image tag or build output."""
    services = {node: config["service"] for node, config in (compose_configs or {}).items()}
    built_images = {service["image"] for service in services.values()
                    if service.get("image") and service.get("build") is not None}
    result = {}
    for node, variant, *_ in prepared:
        execution = variant["execution"]
        keys = set()
        if execution["type"] == "compose":
            keys.add(("compose-project", execution["projectName"]))
            service = services.get(node, {})
            if service.get("image") in built_images:
                keys.add(("image", service["image"]))
            if service.get("build") is not None:
                keys.add(("build", "shared"))
        if execution.get("gradleBootJar"):
            keys.add(("build", "shared"))
        result[node] = sorted(keys)
    return result
