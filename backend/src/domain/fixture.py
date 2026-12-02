"""120 garment cards and 60 request cards collected by a simulated mutual-aid team."""
from random import Random


def sample_rows():
    rng = Random(58226)
    sizes = ("adult_s", "adult_m", "adult_l", "child_s", "child_m")
    tags = ("warm", "hood", "easy_zip", "washable", "rain_shell", "high_vis", "light", "long")
    templates = (("warm", "hood"), ("washable",), ("easy_zip", "warm"), ("rain_shell", "light"), ("long", "warm"))
    rows = []
    for i in range(180):
        if i < 120:
            kind, location = "item", ("west_sort", "market_sort")[i % 2]
            attributes = set(templates[i % len(templates)]) | set(rng.sample(tags, rng.randrange(4)))
            if i in (6, 73):
                attributes.add("legacy_patch")
            priority = 0
        else:
            kind, location = "request", ("meal_desk", "hall_desk")[i % 2]
            attributes = set(templates[(i + i // 5) % len(templates)])
            if i in (129, 149):
                attributes.add("labeled_pocket")
            priority = rng.randrange(4)
        rows.append({"id": f"clothing-{i + 1:03d}", "kind": kind, "size_band": sizes[i % len(sizes)],
                     "tags": ".".join(sorted(attributes)), "queue_days": rng.randrange(1, 25),
                     "priority": priority, "location": location})
    return rows
