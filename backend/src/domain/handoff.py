"""Allocate each garment once while preserving priority across requests."""
from collections import Counter, defaultdict


def _masked_bits(catalog, inactive_by_station, location):
    tags = inactive_by_station.get(location) if inactive_by_station else None
    if not tags or not catalog:
        return 0
    mask = 0
    for index, tag in enumerate(catalog):
        if tag in tags:
            mask |= 1 << (len(catalog) - 1 - index)
    return mask


def _eligible_stock(request, stock, blocked_mask_by_id):
    required = int(request["tag_bitset"], 2)
    choices = []
    for item in stock:
        offered = int(item["tag_bitset"], 2) & ~blocked_mask_by_id.get(item["id"], 0)
        if offered & required == required:
            choices.append(((offered ^ required).bit_count(), -item["queue_days"], item["id"]))
    choices.sort()
    return [item_id for _, _, item_id in choices]


def _add_request(request_id, options, owners, assignments):
    # Find an augmenting path without recursing through an unbounded number of cards.
    path_to_stock = {}
    request_queue = [request_id]
    reached_requests = {request_id}
    for current_request in request_queue:
        for stock_id in options[current_request]:
            if stock_id in path_to_stock:
                continue
            path_to_stock[stock_id] = current_request
            owner = owners.get(stock_id)
            if owner is None:
                while stock_id is not None:
                    applicant = path_to_stock[stock_id]
                    previous = assignments.get(applicant)
                    owners[stock_id] = applicant
                    assignments[applicant] = stock_id
                    stock_id = previous
                return True
            if owner not in reached_requests:
                reached_requests.add(owner)
                request_queue.append(owner)
    return False


def plan(records, capacity, inactive_by_station=None, catalog=None):
    stock_by_size = defaultdict(list)
    stock = {}
    requests = []
    for row in records:
        if row["kind"] == "item" and not row["review"]:
            stock[row["id"]] = row
            stock_by_size[row["size_band"]].append(row)
        elif row["kind"] == "request":
            requests.append(row)

    # Deactivation only removes an offer at the noted station; requests keep
    # requiring the feature, so affected requests find no eligible stock.
    blocked = {}
    if inactive_by_station and catalog:
        for row in stock.values():
            mask = _masked_bits(catalog, inactive_by_station, row["location"])
            if mask:
                blocked[row["id"]] = mask

    options = {
        row["id"]: [] if row["review"]
        else _eligible_stock(row, stock_by_size[row["size_band"]], blocked)
        for row in requests
    }
    requests.sort(key=lambda row: (-row["priority"], len(options[row["id"]]), -row["queue_days"], row["id"]))
    owners, assignments = {}, {}
    capacity_bound = False
    for row in requests:
        if len(assignments) >= capacity:
            capacity_bound = True
            break
        _add_request(row["id"], options, owners, assignments)

    items, awaiting, unavailable, deferred = [], [], [], []
    for row in requests:
        request_id = row["id"]
        selected_id = assignments.get(request_id)
        if selected_id is not None:
            garment = stock[selected_id]
            items.append({"id": request_id, "stock_id": selected_id, "pick_at": garment["location"],
                          "pack_for": row["location"], "size_band": row["size_band"], "priority": row["priority"]})
        elif row["review"]:
            continue
        elif not options[request_id]:
            unavailable.append(request_id)
        elif capacity_bound:
            deferred.append(request_id)
        else:
            awaiting.append(request_id)
    return {
        "items": items, "capacity_unit": "one_garment_pick_and_pack",
        "pulls_by_station": dict(Counter(row["pick_at"] for row in items)),
        "unmapped_request_ids": [row["id"] for row in requests if row["review"]],
        "still_unallocated_ids": awaiting, "no_eligible_stock_ids": unavailable,
        "deferred_until_capacity_ids": deferred,
        "capacity_bound": capacity_bound,
        "deactivated_tags_by_station": {
            station: sorted(tags) for station, tags in (inactive_by_station or {}).items() if tags
        },
    }
