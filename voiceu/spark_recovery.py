"""Shared recovery tools for Spark speech and dialogue generation."""

from contextlib import contextmanager
import re


def _split_text(text):
    words = text.split()
    if len(words) < 3:
        return None
    midpoint = len(words) // 2
    left, right = " ".join(words[:midpoint]), " ".join(words[midpoint:])
    if not re.search(r"[.!?,;:]$", left):
        left += ","
    return left, right


@contextmanager
def _reduced_lora_strength(model, factor=0.55):
    """Temporarily lower active adapter scales for a Spark recovery attempt."""
    root = getattr(model, "model", None)
    named_modules = getattr(root, "named_modules", None)
    modules = []
    if named_modules:
        modules = [module for _, module in named_modules()
                   if hasattr(module, "lora_a") and hasattr(module, "scale")]
    original = [(module, module.scale) for module in modules]
    try:
        for module, scale in original:
            module.scale = scale * factor
        yield
    finally:
        for module, scale in original:
            module.scale = scale
