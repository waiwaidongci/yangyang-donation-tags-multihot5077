"""Handoff criterion for 社区衣物捐赠成包匹配."""


RULE = {"metric": 'catalog_tag_coverage', "operator": '>=', "threshold": 0.95,
        "success_action": 'release_multitag_pick_list', "fallback_action": 'reconcile_uncatalogued_donation_tags'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value >= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
