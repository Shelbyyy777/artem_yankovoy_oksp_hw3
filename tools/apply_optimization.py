"""Применение индексов в выбранной личной схеме."""
from app.db import ROOT, connect

if __name__ == "__main__":
    with connect() as connection:
        connection.execute((ROOT / "optimization.sql").read_text(encoding="utf-8"))
