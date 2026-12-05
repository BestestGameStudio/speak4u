"""Checkpoint inspection and temporary gains on trained LoRA components."""
from __future__ import annotations

import re
from contextlib import contextmanager

import numpy as np

LAYER = re.compile(r"\.layers\.(\d+)\.")


def inventory(weights):
    from safetensors import safe_open

    modules = {}
    with safe_open(weights, framework="np") as source:
        for key in source.keys():
            name, _, factor = key.rpartition(".")
            match = LAYER.search(name)
            if factor not in {"lora_a", "lora_b"} or match is None:
                raise ValueError(f"Unexpected Spark LoRA tensor {key}")
            entry = modules.setdefault(name, {
                "layer": int(match[1]), "projection": name.rsplit(".", 1)[-1],
            })
            entry[factor] = source.get_slice(key).get_shape()
    if not modules:
        raise ValueError("Adapter contains no LoRA tensors")
    for name, entry in modules.items():
        a, b = entry.get("lora_a", []), entry.get("lora_b", [])
        if len(a) != 2 or len(b) != 2 or a[1] != b[0] or not b[0]:
            raise ValueError(f"Inconsistent LoRA factor shapes at {name}")
    return modules


def coordinates(modules):
    """Depth/projection gains and rank-pair contrasts have independent row gains."""
    layers = sorted({info["layer"] for info in modules.values()})
    bands = {int(layer): band for band, group in enumerate(np.array_split(layers, 3))
             for layer in group}
    groups = {}
    for name, info in modules.items():
        groups.setdefault((bands[info["layer"]], info["projection"]), []).append(name)
    axes = []
    bands_names = ("early", "middle", "late")
    for (band, projection), names in sorted(groups.items()):
        axes.append({"id": f"{bands_names[band]}.{projection}", "modules": sorted(names)})
    min_rank = min(info["lora_b"][0] for info in modules.values())
    for first in range(0, min(min_rank, 16) - 1, 2):
        axes.append({"id": f"rank.{first}-vs-{first + 1}", "rows": [first, first + 1]})
    return axes


class Adapter:
    def __init__(self, model, inventory, axes):
        modules = dict(model.named_modules())
        loaded = {name for name, item in modules.items() if hasattr(item, "lora_b")}
        if loaded != set(inventory):
            raise ValueError("Loaded LoRA modules differ from checkpoint inventory")
        self.modules = [modules[name] for name in inventory]
        self.originals = [m.lora_b for m in self.modules]
        self.gains = [np.zeros((len(axes), b.shape[0]), dtype=np.float32) for b in self.originals]
        for (name, info), module, gains in zip(inventory.items(), self.modules, self.gains):
            for factor in ("lora_a", "lora_b"):
                if list(getattr(module, factor).shape) != info[factor]:
                    raise ValueError(f"Loaded shape differs for {name}.{factor}")
            for index, axis in enumerate(axes):
                if "rows" in axis:
                    gains[index, axis["rows"]] = (1, -1)
                elif name in axis["modules"]:
                    gains[index] = 1

    @contextmanager
    def perturb(self, weights):
        import mlx.core as mx

        changed = []
        try:
            for module, original, gains in zip(self.modules, self.originals, self.gains):
                change = weights @ gains
                if np.any(change):
                    changed.append((module, original))
                    multiplier = mx.array((1 + change).astype(np.float32), dtype=original.dtype)
                    module.lora_b = original * multiplier[:, None]
            yield
        finally:
            for module, original in changed:
                module.lora_b = original
