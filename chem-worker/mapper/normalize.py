from __future__ import annotations

import numpy as np

from mapper.molecule import Molecule

def orient_principal_axes(coords: np.ndarray) -> np.ndarray:
    if len(coords) == 0:
        return coords.copy()
    X = coords - coords.mean(axis=0)
    if len(X) < 2:
        return X
    _, _, vt = np.linalg.svd(X, full_matrices=True)
    axes = vt.T.copy()
    projected = X @ axes
    for axis in range(3):
        anchor = np.argmax(np.abs(projected[:, axis]))
        if projected[anchor, axis] < 0:
            axes[:, axis] *= -1
    if np.linalg.det(axes) < 0:
        axes[:, -1] *= -1
    return X @ axes


def normalize_molecule(mol: Molecule) -> Molecule:
    out = mol.copy()
    out.coords = orient_principal_axes(mol.coords)
    return out
