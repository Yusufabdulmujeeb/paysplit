def calculate_split(salary_kobo, rules):
    if (not isinstance(salary_kobo, int) or isinstance(salary_kobo, bool)
            or salary_kobo <= 0):
        raise ValueError("Salary must be a positive whole number of kobo.")

    ordered = sorted(rules, key=lambda r: (r["priority"], r["id"]))
    remaining = salary_kobo
    items = []

    for rule in ordered:
        kind, value = rule["rule_type"], rule["value"]
        if kind == "percent":
            if not 1 <= value <= 100:
                raise ValueError("Percent must be between 1 and 100.")
            requested = salary_kobo * value // 100
        elif kind == "fixed":
            if value <= 0:
                raise ValueError("Fixed amount must be positive.")
            requested = value
        else:
            raise ValueError("Unknown rule type.")

        item = {"rule_id": rule["id"], "requested_kobo": requested,
                "available_kobo": remaining, "allocated_kobo": 0,
                "status": "skipped", "reason": None}

        if requested == 0:
            item["reason"] = "rounds_to_zero"
        elif requested > remaining:
            item["reason"] = "insufficient_funds"
        else:
            item["allocated_kobo"] = requested
            item["status"] = "allocated"
            remaining -= requested
        items.append(item)

    done = [i for i in items if i["status"] == "allocated"]
    if not items:
        status = "no_rules"
    elif len(done) == len(items):
        status = "successful"
    elif done:
        status = "partially_completed"
    else:
        status = "failed"

    return {"items": items, "allocated_kobo": salary_kobo - remaining,
            "remaining_kobo": remaining, "status": status}