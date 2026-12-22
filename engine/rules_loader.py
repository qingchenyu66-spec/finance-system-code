import json
from pathlib import Path

DEFAULT_RULES = Path(__file__).resolve().parents[1] / "config" / "rules.json"


def load_rules(path=None):
    path = Path(path) if path else DEFAULT_RULES
    return json.loads(path.read_text(encoding="utf-8"))
