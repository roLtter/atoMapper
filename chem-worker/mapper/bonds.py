from __future__ import annotations

from rdkit import Chem
from rdkit.Chem import rdDetermineBonds

from mapper.molecule import Molecule

_COVALENT = {
    "H": 0.31,
    "C": 0.76,
    "N": 0.71,
    "O": 0.66,
    "F": 0.64,
    "P": 1.07,
    "S": 1.05,
    "Cl": 0.99,
    "Br": 1.20,
    "I": 1.39,
    "B": 0.84,
    "Si": 1.11,
}

def _radius(sym: str) -> float:
    return _COVALENT.get(sym) or Chem.GetPeriodicTable().GetRcovalent(sym)

def bonds_from_radii(mol: Molecule, tol: float = 0.40) -> set[tuple[int, int]]:
    bonds: set[tuple[int, int]] = set()
    coords = mol.coords
    n = mol.n_atoms
    for i in range(n):
        for j in range(i + 1, n):
            si, sj = mol.symbols[i], mol.symbols[j]
            radii_sum = _radius(si) + _radius(sj)
            distance = float(((coords[i] - coords[j]) ** 2).sum()) ** 0.5
            if 0.55 * radii_sum <= distance <= radii_sum + tol + 1e-6:
                bonds.add((i, j))
    return bonds

def bonds_from_rdkit(mol: Molecule) -> set[tuple[int, int]] | None:
    rw = Chem.RWMol()
    for sym in mol.symbols:
        atom = Chem.Atom(sym)
        rw.AddAtom(atom)
    conf = Chem.Conformer(mol.n_atoms)
    for i, (x, y, z) in enumerate(mol.coords):
        conf.SetAtomPosition(i, (float(x), float(y), float(z)))
    m = rw.GetMol()
    m.AddConformer(conf)
    try:
        rdDetermineBonds.DetermineBonds(m, charge=mol.charge)
    except Exception:
        return None
    bonds: set[tuple[int, int]] = set()
    for b in m.GetBonds():
        i, j = b.GetBeginAtomIdx(), b.GetEndAtomIdx()
        bonds.add((i, j) if i < j else (j, i))
    if not bonds and mol.n_atoms > 1:
        return None
    return bonds

def assign_bonds(mol: Molecule, *, force: bool = False) -> Molecule:
    out = mol.copy()
    if out.bonds and not force:
        return out
    radii = bonds_from_radii(out)
    rdkit = bonds_from_rdkit(out)
    if rdkit is None:
        out.bond_method = "covalent_radii"
        out.bonds = radii
    else:
        out.bond_method = "RDKit"
        out.bonds = rdkit
    if rdkit is not None and rdkit != radii:
        out.bond_warnings.append(f"RDKit/radii disagree on {sorted(rdkit ^ radii)}")
    for i in range(out.n_atoms):
        for j in range(i + 1, out.n_atoms):
            radii_sum = _radius(out.symbols[i]) + _radius(out.symbols[j])
            length = float(((out.coords[i] - out.coords[j]) ** 2).sum() ** 0.5)
            if length < 0.6 * radii_sum:
                out.bond_warnings.append(f"Very short endpoint contact {i}-{j}: {length:.3f} A")
            elif abs(length - radii_sum - 0.4) <= 0.05:
                out.bond_warnings.append(f"Near radii bond cutoff: {i}-{j}")
    for i, element in enumerate(out.symbols):
        typical = {"H": 1, "C": 4, "N": 4, "O": 3, "F": 1}.get(element)
        if typical and sum(i in pair for pair in out.bonds) > typical:
            out.bond_warnings.append(f"Unusual connectivity for {element} at {i}")
    return out
