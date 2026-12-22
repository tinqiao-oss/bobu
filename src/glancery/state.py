"""Fold immutable observations without inferring relationships from timing."""

import time
from datetime import datetime

from . import proc, transcript
from .paths import state_dir
from .store import clean, iso, read_events, records

PRIORITY = {"waiting_approval": 0, "running": 1, "failed": 2, "disconnected": 2,
            "cancelled": 2, "idle": 3, "unknown": 4, "ended": 5}
TERMINAL = {"turn_end", "turn_interrupted", "turn_failed"}
FIELDS = ("model", "cwd", "label", "role", "outcome", "log_path", "parent_session_id",
          "parent_source", "parent_run_id", "retry_of", "transcript_path")
KINDS = TERMINAL | {"session_start", "turn_start", "waiting_approval", "session_end",
                    "run_start", "run_update", "run_end", "activity", "idle"}


def seconds(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def passive_events():
    for data in records(state_dir() / "snapshots/antigravity"):
        state = (clean(data.get("agent_state")) or "").lower()
        if data.get("tool_confirmation_pending") is True:
            kind = "waiting_approval"
        elif state in {"idle", "done", "completed", "stopped"}:
            kind = "idle"
        elif state:
            kind = "activity"
        else:
            continue
        session = data.get("conversation_id")
        yield {"ts": data.get("captured_at"), "source": "antigravity",
               "session_id": session, "event_id": f"snapshot:{session}",
               "kind": kind, "model": data.get("model"), "cwd": data.get("cwd")}


def ordered(events):
    valid = []
    for event in events:
        if not isinstance(event, dict):
            continue
        ts = iso(event.get("ts"))
        eid = clean(event.get("event_id"))
        kind = clean(event.get("kind"))
        if ts and eid and kind in KINDS and clean(event.get("source")):
            valid.append((ts, eid, event))
    seen = set()
    for ts, eid, event in sorted(valid, key=lambda item: item[:2]):
        if eid not in seen:
            seen.add(eid)
            yield dict(event, ts=ts, source=clean(event["source"]))


def observe(card, event):
    kind, ts = event["kind"], event["ts"]
    if kind == "turn_start" or (kind == "activity" and card.get("status") != "running"):
        card["started_at"] = ts
        for key in ("outcome", "background_tasks", "fully_idle"):
            card.pop(key, None)
    for field in FIELDS:
        if value := clean(event.get(field)):
            card[field] = value
    if type(event.get("pid")) is int:
        card["pid"] = event["pid"]
        card["process_started_at"] = event.get("process_started_at")
    for key in ("answer_present", "caller_ambiguous", "fully_idle"):
        if type(event.get(key)) is bool:
            card[key] = event[key]
    for key in ("background_tasks", "exit_code"):
        if type(event.get(key)) is int:
            card[key] = event[key]
    status = "running"
    if kind == "waiting_approval":
        status = kind
    elif kind in ("run_end", "session_end"):
        status = "ended"
        if kind == "run_end":
            if card.get("outcome") == "cancelled":
                status = "cancelled"
            elif card.get("outcome") == "error" or card.get("exit_code"):
                status = "failed"
            if (card.get("exit_code") == 0 and card.get("answer_present") is False
                    or card.get("outcome") == "empty_answer"):
                card["warning"] = "empty_answer"
    elif kind == "turn_failed":
        status = "failed"
    elif kind == "turn_interrupted":
        status = "cancelled"
    elif kind in ("turn_end", "idle"):
        if event.get("fully_idle") is not False and card.get("background_tasks", 0) <= 0:
            status = "idle"
    card.update(status=status, updated_at=ts, last_kind=kind)
    card["timeline"].append({"ts": ts, "kind": kind, "turn_id": clean(event.get("turn_id"))})


def catch_up(card):
    """Apply what the transcript shows after the last hook event."""
    if "session_id" not in card:
        return
    info = transcript.inspect(card["source"], card["session_id"], card.pop("transcript_path", None))
    if info.get("title"):
        card["title"] = info["title"]
    # Finished turns stay finished: bookkeeping can touch the file afterwards.
    active_at = info.get("active_at")
    if not active_at or active_at <= card["updated_at"]:
        return
    if card["status"] == "waiting_approval":
        # Another tool finishing in parallel does not answer this prompt.
        pending = info.get("pending_since")
        if card["source"] != "claude" or (pending and pending <= card["updated_at"]):
            return
    if card["status"] in ("running", "waiting_approval"):
        kind = "turn_interrupted" if info.get("interrupted") else "activity"
        card.update(status="cancelled" if info.get("interrupted") else "running",
                    updated_at=active_at, last_kind=kind)
        card["timeline"].append({"ts": active_at, "kind": kind, "turn_id": None})


def finalize(card, now):
    catch_up(card)
    # Fold from the leaves so that only live descendants keep an ancestor active.
    children = card["children"]
    last_activity = card["updated_at"]
    for child in children:
        finalize(child, now)
        last_activity = max(last_activity, child["last_activity_at"])
    updated = seconds(last_activity)
    age = now - updated
    status = card["status"]
    if status in {"running", "waiting_approval", "idle"}:
        if card.get("pid") and card.get("process_started_at") is not None:
            if not proc.is_process_alive(card["pid"], card["process_started_at"]):
                interrupted = card["last_kind"] in {"turn_start", "waiting_approval", "activity"}
                status = "disconnected" if "run_id" in card or interrupted else "ended"
        elif "run_id" not in card and status == "running" and age > 600:
            status = "unknown"
        if card["last_kind"] == "session_start" and card.get("source") != "antigravity" and age > 30 and status != "ended":
            status = "idle"
    # Other workers' activity cannot confirm an old approval prompt.
    unconfirmed = status == "waiting_approval" and now - seconds(card["updated_at"]) > 120
    if any(c["status"] == "waiting_approval" for c in children):
        status = "waiting_approval"
        unconfirmed |= any(c["waiting_unconfirmed"] for c in children)
    elif status != "waiting_approval" and any(c["status"] == "running" for c in children):
        status = "running"
    end = now if status in ("running", "waiting_approval") else updated
    card.update(status=status, waiting_unconfirmed=unconfirmed, last_activity_at=last_activity,
                last_seen_s=max(0, int(age)), elapsed_s=max(0, int(end - seconds(card["started_at"]))))


def attach(runs, sessions):
    roots = list(sessions.values())
    for rid, run in runs.items():
        chain = []
        prior = run.get("retry_of")
        while prior and prior != rid and prior not in chain and len(chain) < 100:
            chain.append(prior)
            prior = runs.get(prior, {}).get("retry_of")
        if chain:
            run.update(retry_chain=chain, retry_count=len(chain))
        parent = runs.get(run.get("parent_run_id"))
        if parent:
            seen = {rid}
            cursor = parent
            while cursor:
                if cursor["run_id"] in seen or len(seen) >= 40:
                    parent = None
                    break
                seen.add(cursor["run_id"])
                cursor = runs.get(cursor.get("parent_run_id"))
        elif sid := run.get("parent_session_id"):
            matches = [c for (src, session), c in sessions.items() if sid == session
                       and (not run.get("parent_source") or src == run["parent_source"])]
            if len(matches) == 1:
                parent = matches[0]
        if parent:
            parent["children"].append(run)
        else:
            roots.append(run)
    return roots


def fold_events(events, now=None):
    now = time.time() if now is None else seconds(iso(now))
    sessions, runs, finished = {}, {}, set()
    for event in ordered(events):
        source, kind = event["source"], event["kind"]
        is_run = kind.startswith("run_") or (
            kind == "waiting_approval" and bool(clean(event.get("run_id")))
        )
        field = "run_id" if is_run else "session_id"
        identity = clean(event.get(field))
        if not identity:
            continue
        key = identity if is_run else (source, identity)
        cards = runs if is_run else sessions
        turn = clean(event.get("turn_id"))
        if turn and kind in TERMINAL:
            finished.add((key, turn))
        if kind == "turn_start" and (key, turn) in finished:
            continue
        if key not in cards:
            cards[key] = {field: identity, "source": source, "started_at": event["ts"],
                          "children": [], "timeline": []}
        observe(cards[key], event)
    roots = attach(runs, sessions)
    for card in roots:
        finalize(card, now)
    return sorted(roots, key=lambda c: (PRIORITY[c["status"]], -seconds(c["last_activity_at"])))


def get_cards(days=2):
    now = time.time()
    recent = [e for e in passive_events() if iso(e["ts"]) and
              seconds(iso(e["ts"])) >= now - days * 86400]
    return fold_events([*read_events(days), *recent], now)
