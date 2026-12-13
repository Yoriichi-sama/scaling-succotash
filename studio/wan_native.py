"""Validate the actual Wan graph against this worker before submission."""
from wan.handler import sampling_nodes


def choices(info, field):
    fields = info.get("input", {})
    entry = fields.get("required", {}).get(field) or fields.get("optional", {}).get(field)
    if not entry:
        return None
    if isinstance(entry[0], (list, tuple)):
        return entry[0]
    if entry[0] == "COMBO" and len(entry)>1 and isinstance(entry[1], dict):
        return entry[1].get("options")
    return None


def preflight(backend, graph):
    available = backend.preflight(sorted({node["class_type"] for node in graph.values()}))
    for node in graph.values():
        for field, value in node["inputs"].items():
            if not isinstance(value, str) or not value.endswith(".safetensors"):
                continue
            supplied = choices(available[node["class_type"]], field)
            if supplied is not None and value not in supplied:
                raise RuntimeError(f"Wan checkpoint unavailable in ComfyUI: {value}. Check the model paths and reload ComfyUI.")
    schedulers = choices(available["WanVideoSampler"], "scheduler")
    for key in sampling_nodes(graph):
        value = graph[key]["inputs"]["scheduler"]
        if schedulers is not None and value not in schedulers:
            raise RuntimeError(f"Installed WanVideoWrapper does not support sampler {value}.")
