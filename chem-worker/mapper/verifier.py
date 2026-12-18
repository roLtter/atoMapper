from __future__ import annotations

from dataclasses import dataclass

from mapper.metrics import CandidateMetrics, evaluate_candidate
from mapper.molecule import Molecule

@dataclass
class VerifyResult:
    ok: bool
    reason: str
    metrics: CandidateMetrics | None = None

def verify_permutation(mapping: object, n: int) -> VerifyResult:
    if not isinstance(mapping, list):
        return VerifyResult(False, "mapping must be a JSON list")
    if any(type(index) is not int for index in mapping):
        return VerifyResult(False, "mapping indices must be integers")
    if len(mapping) != n:
        return VerifyResult(False, f"mapping length {len(mapping)} != {n}")
    if any(not 0 <= index < n for index in mapping):
        return VerifyResult(False, f"mapping index outside 0..{n - 1}")
    if sorted(mapping) != list(range(n)):
        return VerifyResult(False, "mapping is not a bijection")
    return VerifyResult(True, "ok")


def verify_llm_mapping(
    reactant: Molecule,
    product: Molecule,
    mapping: object,
    *,
    evaluate: bool = True,
) -> VerifyResult:
    if product.n_atoms != reactant.n_atoms:
        return VerifyResult(False, "atom count mismatch")
    checked = verify_permutation(mapping, reactant.n_atoms)
    if not checked.ok:
        return checked
    for i, j in enumerate(mapping):
        if reactant.symbols[i] != product.symbols[j]:
            return VerifyResult(
                False,
                f"element mismatch at reactant {i}: {reactant.symbols[i]} vs {product.symbols[j]}",
            )

    metrics = evaluate_candidate(reactant, product, mapping) if evaluate else None
    return VerifyResult(True, "ok", metrics)
