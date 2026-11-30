"""Pure decision logic of the MinIO trigger (no Airflow, no network): easy to unit-test.

A 'dossier' = all objects stored under  achats-raw/<dossier_id>/...
A dossier is processed when:
  1. it contains at least one real document (pdf, docx, image) - truth.json and temp files are ignored;
  2. nothing was uploaded to it for QUIET_SECONDS (so we never read a half-uploaded dossier);
  3. its 'fingerprint' (list of file names + ETags + sizes) differs from the one already processed.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

ALLOWED_EXT = (".pdf", ".docx", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp")


def dossier_of(key: str) -> Optional[str]:
    """'dossier-002/bc.pdf' -> 'dossier-002'. Objects at the bucket root have no dossier."""
    parts = key.split("/")
    return parts[0] if len(parts) >= 2 and parts[0] else None


def is_document(key: str) -> bool:
    name = key.rsplit("/", 1)[-1].lower()
    if not name or name == "truth.json" or name.startswith(("~$", ".")):
        return False                          # truth.json belongs to the benchmark, never to prod
    return name.endswith(ALLOWED_EXT)


def group_by_dossier(objects: Iterable[dict]) -> Dict[str, List[dict]]:
    """objects: dicts with Key, LastModified (aware datetime), ETag, Size (boto3 list_objects_v2 format)."""
    groups: Dict[str, List[dict]] = {}
    for obj in objects:
        d = dossier_of(obj["Key"])
        if d and is_document(obj["Key"]):
            groups.setdefault(d, []).append(obj)
    return groups


def fingerprint(objs: List[dict]) -> str:
    lines = sorted(f"{o['Key']}|{str(o['ETag']).strip(chr(34))}|{o['Size']}" for o in objs)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def is_quiet(objs: List[dict], now: datetime, quiet_seconds: int) -> bool:
    return max(o["LastModified"] for o in objs) <= now - timedelta(seconds=quiet_seconds)


def should_process(objs: List[dict], state: Optional[dict], now: datetime,
                   quiet_seconds: int, max_attempts: int) -> Tuple[bool, str]:
    if not objs:
        return False, "no document"
    if not is_quiet(objs, now, quiet_seconds):
        return False, "still being uploaded (quiet period not over)"
    if state and state.get("fingerprint") == fingerprint(objs):
        if state.get("status") == "done":
            return False, "already processed (same files)"
        if int(state.get("attempts", 0)) >= max_attempts:
            return False, f"gave up after {max_attempts} failed attempts (same files)"
    return True, "new or changed dossier"


def next_state(objs: List[dict], previous: Optional[dict], ok: bool, now: datetime) -> dict:
    fp = fingerprint(objs)
    same = bool(previous) and previous.get("fingerprint") == fp
    attempts = (int(previous.get("attempts", 0)) if same else 0) + 1
    return {"fingerprint": fp, "status": "done" if ok else "failed", "attempts": attempts,
            "files": sorted(o["Key"] for o in objs), "updated_at": now.isoformat()}


def dumps(state: dict) -> bytes:
    return json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8")
