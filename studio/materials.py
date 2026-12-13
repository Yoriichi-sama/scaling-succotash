"""Pick a small, repeatable mix of catalogue products for each new project."""
import random

from .settings import validate_seed

SELECTION_STRATEGY = "random-2-to-3-per-material-v1"
OPTION_SELECTION_STRATEGY = "two-distinct-mixes-2-to-3-per-material-v2"


def random_products(catalog, seed):
    validate_seed(seed)
    if seed < 0:
        raise ValueError("Resolve the project seed before selecting products")
    # Isolate material selection from model seeds and any other random operations.
    rng = random.Random(f"elevation-materials-v1:{seed}")
    selected = {}
    for kind in ("wood", "marble"):
        products = catalog.get(kind, [])
        if len(products) < 2:
            raise ValueError(f"The catalogue needs at least two {kind} products for automatic selection")
        if any(not all(product.get(field) for field in ("id", "name", "path")) for product in products):
            raise ValueError(f"Each {kind} product needs an ID, name and reference-image path")
        if len({product["id"] for product in products}) != len(products):
            raise ValueError(f"Duplicate {kind} product IDs in the catalogue")
        products = sorted(products, key=lambda product: product["id"])
        count = rng.randint(2, min(3, len(products)))
        selected[kind] = rng.sample(products, count)
    return selected


def random_product_options(catalog, seed):
    """Persist two different sets of both woods and marbles, with no reroll on resume."""
    first = random_products(catalog, seed)
    for kind in ("wood", "marble"):
        if len(catalog[kind]) < 3:
            raise ValueError(f"Two different material options need at least three {kind} products")
    rng = random.Random(f"elevation-material-options-v2:{seed}")
    second = {}
    for kind in ("wood", "marble"):
        pool = sorted(catalog[kind], key=lambda p: p["id"])
        chosen = rng.sample(pool, rng.randint(2, min(3, len(pool))))
        first_ids = {p["id"] for p in first[kind]}
        if {p["id"] for p in chosen} == first_ids:
            alternatives = [p for p in pool if p["id"] not in first_ids]
            if alternatives:
                chosen[-1] = rng.choice(alternatives)
            else:
                chosen = chosen[:2]  # A three-product catalogue: use a different subset.
        second[kind] = chosen
    return {"1": first, "2": second}


def assign_regions(catalog, regions, seed, preferences, reference_root=None):
    """Use existing regions only. Metadata influences selection; no area quotas."""
    from PIL import Image, ImageStat
    from .storage import ROOT
    rng = random.Random(seed)
    assigned, skipped, used = [], [], {}
    desired = preferences.get('palette', 'auto')
    target_light = {'light': .8, 'warm': .6, 'neutral': .55, 'dark-premium': .25, 'earthy': .5, 'monochrome': .5}.get(desired)
    if target_light is None:
        target_light = .25 if preferences.get('theme') in ('dark','dark-luxury','ultra-luxury') else .75 if preferences.get('theme') in ('minimalist','scandinavian') else .55
    for region in regions:
        kind = region['kind']
        pool = [p for p in catalog.get(kind,[]) if p.get('id') not in used.get(kind,set())]
        if not pool:
            skipped.append({'role':region['role'],'reason':'No distinct catalogue product is available'})
            continue
        scores=[]
        for product in pool:
            score=1.0
            tags=product.get('themes',[])
            if tags and preferences.get('theme') in tags: score+=2
            colors=product.get('palettes',[])
            if colors and desired in colors: score+=2
            finishes=product.get('finishes',[])
            if finishes and preferences.get('finish') in finishes: score+=2
            # Soft heuristic only: catalogue photos are not calibrated texture samples.
            with Image.open((reference_root/product['reference']) if reference_root is not None else ROOT/product['path']) as image:
                image=image.convert('RGB');image.thumbnail((64,64))
                luminance=sum(ImageStat.Stat(image).mean)/(3*255)
            score += 1-abs(luminance-target_light)
            scores.append(score)
        chosen=rng.choices(pool,weights=scores,k=1)[0]
        used.setdefault(kind,set()).add(chosen['id'])
        assigned.append({**region,'product':chosen,'selection_seed':seed,'compatibility':'catalogue tags plus reference luminance heuristic'})
    return assigned,skipped
