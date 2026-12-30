"""Export Pydantic v2 JSON Schemas to docs/schema/."""

import json
from pathlib import Path

from signaltrace.core.schemas import ALL_SCHEMA_MODELS


def export_all_schemas(output_dir: Path) -> list[Path]:
    """Write JSON Schema files for every schema model into output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for model in ALL_SCHEMA_MODELS:
        target = output_dir / f"{model.__name__}.schema.json"
        schema = model.model_json_schema()
        target.write_text(
            json.dumps(schema, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written.append(target)
    return written


if __name__ == "__main__":
    export_all_schemas(Path("docs/schema"))
