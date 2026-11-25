"""Load one normalized dossier JSON into the production PostgreSQL schema."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from achatclair.models import DossierAchat

from .db import PROJECT_ROOT, connect_database, persist_dossier


def load_file(json_path: Path, source_root: Path) -> dict:
    """Validate before opening a transaction so malformed JSON writes nothing."""
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    dossier = DossierAchat.model_validate(raw)

    connection = connect_database()
    try:
        with connection:
            with connection.cursor() as cursor:
                return persist_dossier(cursor, dossier, raw, source_root)
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Validate a normalized dossier JSON and load its extracted values into prod."
    )
    parser.add_argument("json_file", type=Path, help="One JSON file matching the DossierAchat contract")
    parser.add_argument(
        "--source-root",
        type=Path,
        default=PROJECT_ROOT,
        help="Root used to find original files when JSON file paths are relative",
    )
    args = parser.parse_args()

    result = load_file(args.json_file, args.source_root.resolve())
    print(f"Loaded production case {result['dossier_id']}")
    print(f"Documents: {len(result['document_ids'])}")


if __name__ == "__main__":
    main()
