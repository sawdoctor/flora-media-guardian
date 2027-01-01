"""Personal display preferences. They never modify health observations or holds."""
from uuid import UUID

LABELS = {"pin": "Pinned", "test": "Test only", "naming": "Naming review"}


def validate(rules):
    if not isinstance(rules, list) or len(rules) > 128:
        raise ValueError("Invalid review preferences")
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("group"), str) or rule["group"] not in LABELS:
            raise ValueError("Unknown review group")
        if set(rule) == {"group", "virtual_id"}:
            value = rule["virtual_id"]
            if not isinstance(value, str) or not UUID(value).int or str(UUID(value)) != value:
                raise ValueError("Use an exact UUID")
            key = ("file", value)
        elif set(rule) == {"group", "instance", "owner_id"}:
            if (rule["instance"] not in ("Radarr HD", "Radarr 4K", "Sonarr")
                    or type(rule["owner_id"]) is not int or rule["owner_id"] <= 0):
                raise ValueError("Invalid library or owner")
            key = (rule["instance"], rule["owner_id"])
        elif set(rule) == {"group", "filename_prefix"}:
            value = rule["filename_prefix"]
            if (rule["group"] == "pin" or not isinstance(value, str) or not value.isprintable()
                    or not 6 <= len(value) <= 160 or "/" in value or "\\" in value or not value.strip()):
                raise ValueError("Invalid filename prefix")
            key = ("prefix", value.casefold())
        else:
            raise ValueError("Unknown rule")
        if key in seen:
            raise ValueError("Conflicting review preferences")
        seen.add(key)
    return rules


def classify(row, rules):
    """An exact file wins. Never infer ownership or priority from a name."""
    owners = row["owners"]
    owner = owners[0] if len(owners) == 1 and owners[0].get("status") == "matched" else None
    group = None
    clues = set()
    for rule in rules:
        if "virtual_id" in rule and rule["virtual_id"] == row["virtual_id"]:
            return rule["group"]
        if (owner and "instance" in rule and rule["instance"] == owner["instance"]
                and rule["owner_id"] == owner.get("owner_id")):
            group = rule["group"]
        if "filename_prefix" in rule and row["name"].casefold().startswith(rule["filename_prefix"].casefold()):
            clues.add(rule["group"])
    if owner:
        return group
    if not owners and len(clues) == 1:
        return clues.pop() + "-clue"
    return None
