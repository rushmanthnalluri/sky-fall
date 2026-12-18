"""Portable semantic steps. Never persist live handles, observations, or approvals."""


def selector(node, nodes):
    if node is None:
        return {}
    parents = {n["id"]: n for n in nodes if n["id"]}
    lineage = []
    p = node["parent"]
    while p in parents and len(lineage) < 8:
        item = parents[p]
        lineage.append((item["role"], item["aid"]))
        p = item["parent"]
    return {
        "role": node["role"],
        "aid": node["aid"],
        "name": node["name"],
        "parents": [list(i) for i in lineage],
    }


def record(app, op, args, node, nodes, parameter="", secret=False):
    fields = {k: v for k, v in args.items() if k != "id"}
    if op == "set_text":
        if not parameter:
            raise ValueError("Choose a variable for recorded input")
        fields = {}
    return {
        "app": app,
        "op": op,
        "selector": selector(node, nodes),
        "args": fields,
        "parameter": parameter,
        "secret": secret,
    }


def resolve(step, obs, repair=None):
    target = step["selector"]
    if not target:
        return None
    nodes = obs["nodes"]
    found = [
        n
        for n in nodes
        if n["id"]
        and n["role"] == target["role"]
        and n["aid"] == target["aid"]
        and n["name"] == target["name"]
        and selector(n, nodes) == target
    ]
    if len(found) == 1:
        return found[0]
    if found or not repair or step["secret"] or step["op"] not in ("focus", "select", "set_text"):
        raise RuntimeError("Missing or ambiguous control")
    op, args = repair.choose({"repair": target, "operation": step["op"]}, obs, True)
    candidates = [n for n in nodes if n["role"] == target["role"] and n["id"] == args.get("id")]
    if op != "focus" or len(candidates) != 1:
        raise RuntimeError("No safe repair")
    return candidates[0]
