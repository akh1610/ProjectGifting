import json
import os
import random
from typing import Any

GIFT_IDEAS = {
    "cozy": "Fleece throw blanket",
    "tech": "Braided fast cable",
    "foodie": "Artisanal cocoa mix",
    "creative": "Dot-grid journal",
}

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")


def _response(status_code: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
            "Access-Control-Allow-Methods": "POST,OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
        },
        "body": json.dumps(payload),
    }


def _normalize_key(name: str) -> str:
    return name.strip().lower()


def _validate_participants(raw: Any) -> tuple[list[dict[str, str]], str | None]:
    if not isinstance(raw, list) or len(raw) < 3:
        return [], "At least 3 participants are required."

    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            return [], "Invalid participant entry."
        name = str(entry.get("name", "")).strip()
        if not name:
            continue
        key = _normalize_key(name)
        if key in seen:
            return [], f"Duplicate participant name: {name}"
        seen.add(key)

        vibe = str(entry.get("vibe", "cozy")).strip().lower()
        if vibe not in GIFT_IDEAS:
            vibe = "cozy"

        cleaned.append(
            {
                "name": name,
                "city": str(entry.get("city", "")).strip() or "Online",
                "vibe": vibe,
                "wishlist": str(entry.get("wishlist", "")).strip() or "Surprise me!",
            }
        )

    if len(cleaned) < 3:
        return [], "At least 3 unique participants are required."
    return cleaned, None


def _build_blocked_set(raw_pairs: Any) -> set[tuple[str, str]]:
    blocked: set[tuple[str, str]] = set()
    if not isinstance(raw_pairs, list):
        return blocked
    for pair in raw_pairs:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            a = _normalize_key(str(pair[0]))
            b = _normalize_key(str(pair[1]))
            if a and b and a != b:
                blocked.add((a, b))
                blocked.add((b, a))
    return blocked


def _solve_hamiltonian_cycle(
    names: list[str], blocked: set[tuple[str, str]]
) -> list[str] | None:
    """Return a single directed cycle [r0, r1, ...] where names[i] -> rec[i]."""
    n = len(names)
    keys = [_normalize_key(x) for x in names]
    start = 0
    visited = [False] * n
    visited[start] = True
    path = [start]

    def dfs(curr: int) -> bool:
        if len(path) == n:
            return (keys[curr], keys[start]) not in blocked

        candidates = [i for i in range(n) if not visited[i]]
        random.shuffle(candidates)
        for nxt in candidates:
            if (keys[curr], keys[nxt]) in blocked:
                continue
            visited[nxt] = True
            path.append(nxt)
            if dfs(nxt):
                return True
            path.pop()
            visited[nxt] = False
        return False

    if not dfs(start):
        return None

    receivers = [""] * n
    for i in range(n):
        giver_idx = path[i]
        rec_idx = path[(i + 1) % n]
        receivers[giver_idx] = names[rec_idx]
    return receivers


def _build_assignments(
    participants: list[dict[str, str]],
    receivers: list[str],
    budget: int,
) -> list[dict[str, Any]]:
    by_key = {_normalize_key(p["name"]): p for p in participants}
    out = []
    for giver_obj, rec_name in zip(participants, receivers):
        rec_obj = by_key[_normalize_key(rec_name)]
        out.append(
            {
                "giver": giver_obj["name"],
                "receiver": rec_obj["name"],
                "city": rec_obj["city"],
                "wishlist": rec_obj["wishlist"],
                "vibe": rec_obj["vibe"],
                "giftIdea": GIFT_IDEAS.get(rec_obj["vibe"], "Winter mug"),
                "budget": budget,
            }
        )
    return out


def _handle_draw(body: dict[str, Any]) -> dict[str, Any]:
    participants, err = _validate_participants(body.get("participants"))
    if err:
        return _response(400, {"error": err})

    blocked = _build_blocked_set(body.get("blockedPairs", []))
    try:
        budget = int(body.get("budget", 500))
    except (TypeError, ValueError):
        budget = 500

    names = [p["name"] for p in participants]
    receivers = _solve_hamiltonian_cycle(names, blocked)
    if receivers is None:
        return _response(
            422,
            {"error": "No valid Secret Santa loop exists with those blocked pairs."},
        )

    assignments = _build_assignments(participants, receivers, budget)
    return _response(200, {"assignments": assignments, "repaired": False})


def _handle_dropout(body: dict[str, Any]) -> dict[str, Any]:
    dropped_raw = str(body.get("droppedName", "")).strip()
    if not dropped_raw:
        return _response(400, {"error": "droppedName is required."})
    dropped_key = _normalize_key(dropped_raw)

    raw_assignments = body.get("assignments")
    if not isinstance(raw_assignments, list) or len(raw_assignments) <= 3:
        return _response(
            400, {"error": "Need at least 4 participants in current cycle to drop one."}
        )

    blocked = _build_blocked_set(body.get("blockedPairs", []))
    try:
        budget = int(body.get("budget", 500))
    except (TypeError, ValueError):
        budget = 500

    giver_to_rec: dict[str, str] = {}
    meta_by_key: dict[str, dict[str, str]] = {}
    for row in raw_assignments:
        if not isinstance(row, dict):
            return _response(400, {"error": "Invalid assignment row."})
        g = str(row.get("giver", "")).strip()
        r = str(row.get("receiver", "")).strip()
        if not g or not r:
            return _response(400, {"error": "Assignment missing giver or receiver."})
        giver_to_rec[_normalize_key(g)] = r
        meta_by_key.setdefault(
            _normalize_key(g),
            {
                "name": g,
                "city": str(row.get("city", "Online")).strip() or "Online",
                "vibe": str(row.get("vibe", "cozy")).strip().lower() or "cozy",
                "wishlist": str(row.get("wishlist", "Surprise me!")).strip()
                or "Surprise me!",
            },
        )

    if dropped_key not in giver_to_rec:
        return _response(404, {"error": f"Participant not found: {dropped_raw}"})

    # O(1) lookup of predecessor (giver -> dropped) and successor (dropped -> next)
    prev_giver_key = next(
        (gk for gk, rk in giver_to_rec.items() if _normalize_key(rk) == dropped_key),
        None,
    )
    next_rec_name = giver_to_rec[dropped_key]
    next_rec_key = _normalize_key(next_rec_name)

    if prev_giver_key is None:
        return _response(400, {"error": "Could not locate predecessor in cycle."})

    # Splice out dropped: prev_giver -> next_rec
    if (prev_giver_key, next_rec_key) in blocked:
        return _response(
            409,
            {
                "error": (
                    f"Direct dropout splice would pair {meta_by_key[prev_giver_key]['name']} "
                    f"with {next_rec_name}, which is on the blocked list."
                ),
                "conflict": {
                    "giver": meta_by_key[prev_giver_key]["name"],
                    "receiver": next_rec_name,
                },
            },
        )

    remaining_keys = [k for k in giver_to_rec if k != dropped_key]
    remaining_participants = [meta_by_key[k] for k in remaining_keys]
    remaining_receivers = [
        next_rec_name if k == prev_giver_key else giver_to_rec[k]
        for k in remaining_keys
    ]

    assignments = _build_assignments(remaining_participants, remaining_receivers, budget)
    return _response(
        200,
        {
            "assignments": assignments,
            "repaired": True,
            "changedGiver": meta_by_key[prev_giver_key]["name"],
            "dropped": meta_by_key[dropped_key]["name"],
        },
    )


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    method = (
        event.get("requestContext", {}).get("http", {}).get("method")
        or event.get("httpMethod")
        or ""
    ).upper()
    if method == "OPTIONS":
        return _response(204, {})

    raw_body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64

        raw_body = base64.b64decode(raw_body).decode("utf-8")

    try:
        body = json.loads(raw_body)
    except json.JSONDecodeError:
        return _response(400, {"error": "Invalid JSON body."})

    action = str(body.get("action", "draw")).strip().lower()
    if action == "draw":
        return _handle_draw(body)
    if action == "dropout":
        return _handle_dropout(body)
    return _response(400, {"error": "Unsupported action. Use 'draw' or 'dropout'."})
    
