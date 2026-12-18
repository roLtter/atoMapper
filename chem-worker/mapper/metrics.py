from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from mapper.align import apply_transform, kabsch
from mapper.bonds import _radius
from mapper.molecule import Molecule


@dataclass
class CandidateMetrics:
    mapping: list[int]
    rmsd: float
    max_displacement: float
    min_lerp_distance: float | None
    broken_bonds: list[tuple[int, int]]
    formed_bonds: list[tuple[int, int]]
    alignment: dict
    bond_details: dict
    contacts: list[dict]

    @property
    def n_bond_changes(self) -> int:
        return len(self.broken_bonds) + len(self.formed_bonds)


def bond_changes(reactant: Molecule, product_reordered: Molecule) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    return sorted(reactant.bonds - product_reordered.bonds), sorted(product_reordered.bonds - reactant.bonds)


def _interpolation_minima(P: np.ndarray, Q: np.ndarray):
    i, j = np.triu_indices(len(P), 1)
    start, end = P[i] - P[j], Q[i] - Q[j]
    delta = end - start
    speed2 = np.einsum("ij,ij->i", delta, delta)
    t = np.divide(-np.einsum("ij,ij->i", start, delta), speed2,
                  out=np.zeros_like(speed2, dtype=float), where=speed2 > 0).clip(0, 1)
    distance = np.linalg.norm(start + t[:, None] * delta, axis=1)
    return i, j, t, distance, np.linalg.norm(start, axis=1), np.linalg.norm(end, axis=1)


def min_distance_along_lerp(P: np.ndarray, Q: np.ndarray) -> float | None:
    distance = _interpolation_minima(P, Q)[3]
    return float(distance.min()) if distance.size else None


def heavy_alignment_defined(coords: np.ndarray) -> bool:
    return len(coords) >= 3 and np.linalg.matrix_rank(coords - coords.mean(axis=0), tol=1e-8) >= 2


def evaluate_candidate(reactant: Molecule, product: Molecule, mapping: list[int],
                       *, heavy_fit: bool | None = None) -> CandidateMetrics:
    reordered = product.reorder(mapping)
    broken, formed = bond_changes(reactant, reordered)
    heavy = np.asarray(reactant.heavy_indices(), dtype=int)
    hydrogen = np.flatnonzero(np.asarray(reactant.symbols) == "H")
    if heavy_fit is None:
        heavy_fit = not (broken or formed)
    P, Q = reactant.coords, reordered.coords
    heavy_defined = heavy_alignment_defined(P[heavy]) and heavy_alignment_defined(Q[heavy])
    if heavy_defined:
        p0, q0 = P[heavy] - P[heavy].mean(axis=0), Q[heavy] - Q[heavy].mean(axis=0)
        heavy_defined = np.linalg.matrix_rank(q0.T @ p0, tol=1e-8) >= 2
    if heavy_fit and heavy_defined:
        mode = "heavy"
        R, t, _ = kabsch(P[heavy], Q[heavy])
    else:
        mode = "all_atom_fallback" if heavy_fit and heavy.size else "all_atom"
        R, t, _ = kabsch(P, Q)
    aligned = apply_transform(Q, R, t)
    disp = np.linalg.norm(P - aligned, axis=1)

    def group_rmsd(indices):
        return float(np.sqrt(np.mean(disp[indices] ** 2))) if len(indices) else None

    i, j, tau, distance, start, end = _interpolation_minima(P, aligned)
    radius = np.array([_radius(s) for s in reactant.symbols])
    common = reactant.bonds & reordered.bonds
    endpoint_bonds = reactant.bonds | reordered.bonds
    contacts = []
    potential = (distance < 0.65 * (radius[i] + radius[j])) | (distance < 0.75 * np.minimum(start, end))
    for k in np.flatnonzero(potential):
        pair = int(i[k]), int(j[k])
        if pair in common and distance[k] < 0.75 * min(start[k], end[k]):
            kind = "compressed_preserved_bond"
        elif pair not in endpoint_bonds and distance[k] < 0.65 * (radius[i[k]] + radius[j[k]]):
            kind = "close_nonbonded_pair"
        else:
            continue
        contacts.append({"atoms": pair, "distance": float(distance[k]), "t": float(tau[k]), "type": kind})

    def details(bonds):
        return [{"atoms": (a, b), "elements": (reactant.symbols[a], reactant.symbols[b]),
                 "type": "hydrogen" if "H" in (reactant.symbols[a], reactant.symbols[b]) else "heavy",
                 "reactant_distance": float(np.linalg.norm(P[a] - P[b])),
                 "product_distance": float(np.linalg.norm(Q[a] - Q[b]))} for a, b in bonds]

    rmsd = float(np.sqrt(np.mean(disp ** 2)))
    return CandidateMetrics(
        mapping=list(mapping), rmsd=rmsd, max_displacement=float(disp.max()),
        min_lerp_distance=float(distance.min()) if distance.size else None,
        broken_bonds=broken, formed_bonds=formed,
        alignment={"mode": mode, "rotation": R.tolist(), "translation": t.tolist(),
                   "rmsd_heavy": group_rmsd(heavy), "rmsd_H": group_rmsd(hydrogen), "rmsd_all": rmsd},
        bond_details={"broken": details(broken), "formed": details(formed)},
        contacts=contacts,
    )


def graph_geometry_key(c: CandidateMetrics) -> tuple:
    def bucket(value):
        return round((value or 0.0) / 1e-6)
    return (c.n_bond_changes, bucket(c.alignment["rmsd_heavy"]), bucket(c.alignment["rmsd_H"]),
            bucket(c.rmsd), bucket(c.max_displacement), len(c.contacts), tuple(c.mapping))


def rank_candidates(reactant: Molecule, product: Molecule, mappings: list[list[int]]) -> list[CandidateMetrics]:
    return sorted((evaluate_candidate(reactant, product, m) for m in mappings), key=graph_geometry_key)
