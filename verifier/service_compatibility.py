"""Check a reviewed OpenAPI contract and exercise a rolling HTTP deployment."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from injector_core.observation import _plan_observation, _record_http
from injector_core.observation_contract import read_document
from injector_core.registry import RegistryError
from injector_core.runtime import check_observation_idle, check_recording_requirements, select_plan
from injector_core.strict_json import decode_json

from .change_reports import MAX_REPORT_BYTES


SIDES = ("baseline", "candidate")
PAIRINGS = tuple((consumer, provider) for consumer in SIDES for provider in SIDES)


def plan_edge(project, check):
    scenario = read_document(Path(check["scenario"]), "scenario")
    if scenario["schemaVersion"] != 1:
        raise RegistryError("Service compatibility requires an HTTP dependency observation scenario")
    if not check["expect"].get("fields", {}).keys() <= set(scenario.get("targetFields", [])):
        raise RegistryError("The HTTP scenario must record the expected target fields")
    consumer, provider = check["consumer"], scenario["dependency"]
    _, graph = select_plan(project, None, check["profile"], registry=check["registry"])
    steps = {step["node"]: step for step in graph["steps"]}
    if consumer not in steps or provider not in steps[consumer]["dependencies"]:
        raise RegistryError("Select a direct consumer and provider edge in the registry profile")
    if any(steps[node]["runner"] != "process" or "sourceProject" in steps[node] for node in (consumer, provider)):
        raise RegistryError("Service compatibility requires local process consumer and provider runners")
    affected = {provider}
    for step in graph["steps"]:
        if affected.intersection(step["dependencies"]):
            affected.add(step["node"])
    edge = {"consumer": consumer, "provider": provider, "endpoint": scenario["dependencyEndpoint"],
            "affectedConsumers": sorted(node for node in affected - {provider} if steps[node]["kind"] == "application")}
    return edge, scenario


def compare_openapi(specs, evidence, execute):
    try:
        for side, path in specs.items():
            if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_REPORT_BYTES:
                raise ValueError(f"Missing or invalid {side} OpenAPI document")
        executable = shutil.which("oasdiff")
        if executable is None:
            raise ValueError("oasdiff is unavailable on PATH")
        config = evidence / "oasdiff.yaml"
        config.write_text("{}\n", encoding="utf-8")
        env = dict(os.environ)
        env.pop("OASDIFF_CONFIG", None)
        flags = ["--config", str(config), "--allow-external-refs=false", "--fail-on", "ERR", "--format", "json"]
        copies = []
        for side, path in specs.items():
            copy = evidence / f"{side}.openapi{path.suffix}"
            shutil.copyfile(path, copy)
            copies.append(str(copy))
            validation = evidence / f"{side}-validation.json"
            _, errors, _ = _oasdiff([executable, "validate", str(copy), *flags], validation, env, execute)
            if errors:
                return {"verdict": "inconclusive", "reason": f"Invalid {side} OpenAPI document", "report": validation.name}
        output = evidence / "oasdiff.json"
        code, errors, changes = _oasdiff([executable, "breaking", *copies, *flags], output, env, execute)
        return {"verdict": "failed" if errors else "passed", "breakingCount": errors, "findingCount": len(changes),
                "findings": changes[:20], "exitCode": code, "report": output.name}
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return {"verdict": "inconclusive", "reason": str(error)}


def _oasdiff(command, output, env, execute):
    code = execute(command, output, env)
    if code not in (0, 1) or output.stat().st_size > MAX_REPORT_BYTES:
        raise ValueError(f"oasdiff did not produce usable results (exit {code})")
    changes = decode_json(output.read_text(encoding="utf-8"))
    if not isinstance(changes, list) or any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
                                            or type(item.get("level")) is not int or item["level"] not in (1, 2, 3)
                                            for item in changes):
        raise ValueError("Expected oasdiff JSON findings with severity levels")
    errors = sum(item["level"] == 3 for item in changes)
    if code != int(bool(errors)):
        raise ValueError("oasdiff exit code and findings disagree")
    return code, errors, changes


def _pair_observation(consumer, provider, check, scenario, output):
    target, profile, registry = check["consumer"], check["profile"], check["registry"]
    node_projects = {scenario["dependency"]: provider}
    data, plan = select_plan(consumer, target, profile, registry=registry)
    check_observation_idle(consumer, registry=registry)
    check_recording_requirements(consumer, target, data, plan, registry=registry, node_projects=node_projects)
    observation = _plan_observation(scenario, data, plan)
    _record_http(consumer, target, profile, observation, output, registry, node_projects=node_projects)
    recorded = read_document(output, "observation")
    if recorded["coverage"] != "observed":
        return {"verdict": "inconclusive", "reason": "The consumer did not provide complete HTTP edge evidence"}
    target = recorded["target"]
    statuses = [call["status"] for call in recorded["calls"]]
    expected = check["expect"]
    fields = target["fields"]
    matched = all(key in fields and type(fields[key]) is type(value) and fields[key] == value
                  for key, value in expected.get("fields", {}).items())
    passed = target["status"] == expected["status"] and matched and all(200 <= code < 300 for code in statuses)
    return {"verdict": "passed" if passed else "failed", "targetStatus": target["status"],
            "providerStatuses": statuses, "targetFieldsMatched": matched}


def verify_matrix(check, scenario, scratch, evidence, revisions, checkout, before_pair):
    pairs = []
    for consumer, provider in PAIRINGS:
        document = evidence / f"{consumer}-{provider}.json"
        pair = {"consumerSide": consumer, "providerSide": provider, "consumerRevision": revisions[consumer],
                "providerRevision": revisions[provider]}
        with tempfile.TemporaryDirectory(prefix="pair-", dir=scratch) as directory:
            try:
                before_pair()
                consumer_path = Path(directory) / consumer
                checkout(consumer, consumer_path)
                provider_path = consumer_path
                if consumer != provider:
                    provider_path = Path(directory) / provider
                    checkout(provider, provider_path)
                pair.update(_pair_observation(consumer_path, provider_path, check, scenario, document))
                before_pair()
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                pair.update(verdict="inconclusive", reason=str(error))
        if document.is_file():
            pair["report"] = document.name
        pairs.append(pair)
    return pairs
