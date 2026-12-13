"""Resolve random project seeds once, before the first generation."""
import secrets

SEED_LIMIT = 2**63 - 200  # Reserve space for the stage/option offsets.
REFERENCE_PIPELINE = "2511-cleanup-qwen21-reference-products"
CREATIVE_PIPELINE = "2511-two-designs-qwen21-bf16-materials"
DIRECT_PIPELINE = "2511-cleanup-qwen21-bf16-direct-60"
V18_PIPELINE = "v18-complete-building-masked-products"
DEFAULT_PIPELINE = V18_PIPELINE


def validate_seed(seed):
    if type(seed) is not int or not (seed == -1 or 0 <= seed < SEED_LIMIT):
        raise ValueError("Seed must be -1 for random, or an integer from 0 to 2^63-201")
    return seed


def resolve_seed(seed=-1):
    validate_seed(seed)
    return secrets.randbelow(SEED_LIMIT) if seed == -1 else seed
