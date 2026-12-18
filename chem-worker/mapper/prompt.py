from __future__ import annotations

import json

from mapper.molecule import Molecule

MAPPING_RULES = """mapping[i] is the original zero-based product row for reactant row i.
Verify the list contains each integer 0..n-1 once and preserves every element.
Coordinates may be independently oriented. Compare symmetry alternatives after proper
heavy-atom alignment, then compare H positions using that same transform.
Distinguish conformational changes from changes in inferred connectivity.
Keep H on its corresponding heavy atom unless proposing a chemically plausible transfer.
Inferred connectivity may contain uncertain contacts and excludes bond order.
"""

SYSTEM_PROMPT = """Propose an atom correspondence for ORCA NEB.
Return only {"mapping":[p0,p1,...]} with optional numeric confidence.
""" + MAPPING_RULES + "The service produces and aligns the final XYZ files.\n"

MANUAL_CHAT_PROMPT = """Propose an atom correspondence for ORCA NEB using the attached
reactant_norm.xyz and product_norm.xyz.

""" + MAPPING_RULES + """
Your final reply must consist exclusively of exactly these three downloadable files.
Use your file creation tool. Leave the message body empty: no greeting,
explanations, comments, summaries, tables, reports, Markdown or code blocks.
Do not attach any additional files or archives. Each XYZ file must retain the
two original header lines and contain exactly n atom rows. Do not add or edit
comments in any output file.

1. mapping.json: one JSON object {"index_base":0,"mapping":[p0,p1,...]}.
   An optional numeric confidence field is allowed.
2. reactant_mapped.xyz: copy reactant_norm.xyz verbatim.
3. product_mapped.xyz: copy the first two lines of product_norm.xyz. For
   each reactant row i, copy the exact atom line mapping[i] from product_norm.xyz
   into output row i. Indices count atom rows only, starting at zero.

Keep the coordinate text of each atom line unchanged. Any alignment you use
internally is for comparing candidates only. Before attaching the files, verify
that the reactant is unchanged and that every product output row exactly equals
the source atom row selected by mapping[i]. Attach only the three named files.

The following JSON gives inferred connectivity, indexed from zero.
"""


def build_user_prompt(reactant: Molecule, product: Molecule, *, compact: bool = False) -> str:
    payload = {
        "n": reactant.n_atoms,
        "R_el": reactant.symbols,
        "P_el": product.symbols,
        "R_bonds": sorted(list(reactant.bonds)),
        "P_bonds": sorted(list(product.bonds)),
        "R_bond_warnings": reactant.bond_warnings,
        "P_bond_warnings": product.bond_warnings,
    }
    if not compact:
        payload["R_xyz"] = [[round(float(x), 3) for x in row] for row in reactant.coords.tolist()]
        payload["P_xyz"] = [[round(float(x), 3) for x in row] for row in product.coords.tolist()]
    return json.dumps(payload, separators=(",", ":"))


def sanitize_reject_reason(reason: str) -> str:
    low = reason.lower()
    if "element mismatch" in low:
        return "element mismatch: mapping[i] must keep the same element as reactant[i]"
    if "bijection" in low or "not a bijection" in low:
        return "mapping must be a bijection (permutation of 0..n-1)"
    if "length" in low:
        return "mapping length must equal n"
    return reason


def build_repair_prompt(
    reactant: Molecule,
    product: Molecule,
    *,
    bad_mapping: list[int],
    reason: str,
    compact: bool = False,
) -> str:
    base = json.loads(build_user_prompt(reactant, product, compact=compact))
    base["previous_mapping"] = bad_mapping
    base["reject_reason"] = sanitize_reject_reason(reason)
    return json.dumps(base, separators=(",", ":"))
