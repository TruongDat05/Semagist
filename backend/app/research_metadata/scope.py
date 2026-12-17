"""The Discover field picker defines the scope of the local harvest."""
from backend.app.catalog import CATEGORIES

from .schemas import GROUPS
from .sources import enabled


def website_fields(stem: bool):
    if stem and enabled("STEM"):
        return [
            {"id": code, "name": name, "group": group}
            for group, codes in GROUPS.items() for code, name in codes.items()
        ]
    return CATEGORIES


def supported_codes() -> set[str]:
    return {field["id"] for field in website_fields(stem=True)}


# Equivalences from https://arxiv.org/category_taxonomy. These do not add fields.
ALIASES = {
    "cs.NA": "math.NA", "cs.SY": "eess.SY", "math.IT": "cs.IT",
    "math.MP": "math-ph", "q-fin.EC": "econ.GN", "stat.TH": "math.ST",
}


def equivalent_codes(fields):
    codes = set(fields)
    for alias, canonical in ALIASES.items():
        if alias in codes or canonical in codes:
            codes.update((alias, canonical))
    return codes
