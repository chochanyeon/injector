"""Bounded dependency scheduling for sandbox launches."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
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
    completed = set()
    active = {}
    admitted = set(remaining)
    aborted = Event()

    def check():
        if aborted.is_set():
            raise LaunchAborted()
        cancel()

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        try:
            while remaining or active:
                check()
                for node, item in list(remaining.items()):
                    if len(active) == jobs:
                        break
                    dependencies = set(item[1]["dependencies"]) & admitted
                    if dependencies <= completed:
                        active[pool.submit(launch, item, check)] = node
                        del remaining[node]
                if not active:
                    raise RuntimeError("dependency scheduler has no runnable nodes")
                done, _ = wait(active, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    node = active.pop(future)
                    future.result()
                    completed.add(node)
        finally:
            aborted.set()
            # The executor joins active launches before the caller removes any owned resources.
