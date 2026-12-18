from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from mapper.align import apply_transform, kabsch
from mapper.metrics import CandidateMetrics
from mapper.molecule import Molecule
from mapper.xyz import write_xyz


@dataclass
class MappingResult:
    reactant: Molecule
    product_mapped: Molecule
    mapping: list[int]
    metrics: CandidateMetrics
    candidates: list[CandidateMetrics]
    report_lines: list[str]
    metadata: dict
    raw_metrics: CandidateMetrics

    def write(self, out_dir: str | Path) -> dict[str, Path]:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        paths = {
            "reactant_mapped.xyz": out / "reactant_mapped.xyz",
            "product_mapped.xyz": out / "product_mapped.xyz",
            "mapping.json": out / "mapping.json",
            "report.md": out / "report.md",
        }
        paths["reactant_mapped.xyz"].write_text(write_xyz(self.reactant, "reactant"), encoding="utf-8")
        paths["product_mapped.xyz"].write_text(
            write_xyz(self.product_mapped, "product mapped+aligned"),
            encoding="utf-8",
        )
        payload = {
            **self.metadata,
            **asdict(self.metrics),
            "raw_metrics": asdict(self.raw_metrics),
            "candidates": [asdict(candidate) for candidate in self.candidates],
        }
        paths["mapping.json"].write_text(json.dumps(payload, indent=2, allow_nan=False), encoding="utf-8")
        paths["report.md"].write_text("\n".join(self.report_lines) + "\n", encoding="utf-8")
        return paths


def aligned_product(reactant: Molecule, product_reordered: Molecule) -> Molecule:
    R, t, _ = kabsch(reactant.coords, product_reordered.coords)
    out = product_reordered.copy()
    out.coords = apply_transform(product_reordered.coords, R, t)
    return out
