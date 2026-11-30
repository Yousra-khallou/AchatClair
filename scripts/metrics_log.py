"""One-line structured metrics, printed to stdout and collected by the Airflow DAG.
Usage:  from scripts.metrics_log import emit ;  emit("document", file="bc.pdf", seconds=12.3)"""
import json


def emit(event: str, **fields) -> None:
    print("[metrics] " + json.dumps({"event": event, **fields}, ensure_ascii=False, default=str), flush=True)