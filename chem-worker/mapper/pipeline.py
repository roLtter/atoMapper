from __future__ import annotations

import json
import math
from time import perf_counter

import numpy as np
from dataclasses import dataclass, replace
from pathlib import Path

from mapper.align import apply_transform
from mapper.bonds import assign_bonds
from mapper.candidates import reaction_candidates, search_isomorphisms
from mapper.llm import LLMConfig, LLMProvider, RESPONSE_SCHEMA, make_llm_provider
from mapper.metrics import evaluate_candidate, graph_geometry_key
from mapper.molecule import Molecule
from mapper.normalize import normalize_molecule
from mapper.output import MappingResult
from mapper.prompt import (
    MANUAL_CHAT_PROMPT,
    SYSTEM_PROMPT,
    build_repair_prompt,
    build_user_prompt,
)
from mapper.verifier import verify_llm_mapping, verify_permutation
from mapper.xyz import assert_same_composition, parse_xyz, write_xyz


def _load(source: str | Path | bytes | Molecule) -> Molecule:
    molecule = source.copy() if isinstance(source, Molecule) else parse_xyz(source)
    if not 1 <= molecule.n_atoms <= 100:
        raise ValueError("atom count must be between 1 and 100")
    return molecule


def _postprocess(
    reactant, product, proposal, confidence, report, out_dir, *,
    provenance, max_maps=256, search_seconds=5.0, ambiguity_tolerance=0.02,
    cancelled=None, preferred=None,
):
    checked = verify_llm_mapping(reactant, product, proposal, evaluate=False)
    if not checked.ok:
        raise ValueError(f"mapping rejected: {checked.reason}")
    start = perf_counter()
    raw = evaluate_candidate(reactant, product, proposal)
    evaluated = {tuple(proposal): raw}

    def evaluate(mapping, *, heavy_fit=None):
        key = tuple(mapping)
        if key not in evaluated and verify_llm_mapping(reactant, product, mapping, evaluate=False).ok:
            evaluated[key] = evaluate_candidate(reactant, product, mapping, heavy_fit=heavy_fit)

    mappings, truncated, graph_maps = search_isomorphisms(
        reactant, product, max_maps=max_maps, seconds=search_seconds, cancelled=cancelled,
        on_mapping=evaluate,
    )
    conformation = bool(mappings) or raw.n_bond_changes == 0
    if conformation and raw.n_bond_changes:
        raw = evaluate_candidate(reactant, product, proposal, heavy_fit=True)
        evaluated[tuple(proposal)] = raw
    if not conformation:
        deadline = start + search_seconds
        for mapping in reaction_candidates(reactant, product, proposal):
            if cancelled is not None and cancelled():
                raise InterruptedError("mapping search cancelled")
            if perf_counter() >= deadline:
                truncated = True
                break
            evaluate(mapping, heavy_fit=False)
    candidates = sorted(evaluated.values(), key=graph_geometry_key)
    review = False
    if conformation:
        best = candidates[0]
        method = "graph_heavy_geometry"
        reason = "Preserved connectivity, then heavy and hydrogen RMSD under the same transform."
    else:
        best = raw
        method = "llm_reaction"
        reason = "Preserved the proposal for changed connectivity."
        for candidate in candidates:
            if candidate is raw:
                continue
            geometry_improves = candidate.rmsd + ambiguity_tolerance < raw.rmsd
            chemistry_improves = (
                0 < candidate.n_bond_changes < raw.n_bond_changes
                and set(candidate.broken_bonds) <= set(raw.broken_bonds)
                and set(candidate.formed_bonds) <= set(raw.formed_bonds)
            )
            clean_graphs = not (reactant.bond_warnings or product.bond_warnings)
            if (chemistry_improves and geometry_improves and clean_graphs
                    and candidate.contacts == raw.contacts):
                best, method = candidate, "graph_reaction_alternative"
                reason = "Removed extra changes while retaining the remaining proposed changes and improving RMSD."
                break
            if geometry_improves or candidate.n_bond_changes < raw.n_bond_changes:
                review = True

    recommended = best
    ranked = [recommended, *(candidate for candidate in candidates if candidate is not recommended)]
    top = ranked[:8]

    def close(a, b):
        return all(abs((a.alignment[k] or 0) - (b.alignment[k] or 0)) <= ambiguity_tolerance
                   for k in ("rmsd_heavy", "rmsd_H", "rmsd_all"))

    if preferred is not None:
        checked = verify_llm_mapping(reactant, product, preferred, evaluate=False)
        if not checked.ok or tuple(preferred) not in evaluated:
            raise ValueError("preferred mapping was not evaluated for this pair")
        best = evaluated[tuple(preferred)]
        method = "user_selection"
        reason = "Selected by the user from evaluated alternatives."

    near = [c for c in candidates if c is not best and c.n_bond_changes == best.n_bond_changes and close(c, best)]
    ambiguous = bool(near)
    corrected = best.mapping != proposal
    warnings = [f"{side}: {warning}" for side, mol in (("Reactant", reactant), ("Product", product))
                for warning in mol.bond_warnings]
    if best.alignment["mode"] == "all_atom_fallback":
        warnings.append("Heavy-atom fit underdetermined; used all atoms for the proper rotation.")
    if truncated:
        warnings.append("Search budget reached; other mappings may be preferable.")
    if ambiguous:
        warnings.append("Geometrically close correspondences exist for the inferred graph.")
    if best.contacts:
        warnings.append("Close contacts along linear interpolation require review.")
    if review:
        warnings.append("Reaction candidates disagree on geometry or inferred bond changes.")
    status = ("review_required" if review or truncated or best.contacts or
              reactant.bond_warnings or product.bond_warnings else
              "ambiguous" if ambiguous else "alternative_selected" if corrected else "valid")
    if type(confidence) not in (int, float) or (type(confidence) is float and not math.isfinite(confidence)):
        confidence = None
    reordered = product.reorder(best.mapping)
    reordered.coords = apply_transform(reordered.coords, np.asarray(best.alignment["rotation"]),
                                       np.asarray(best.alignment["translation"]))

    # Human-readable reports use the same row numbers as the 3D viewer.
    def row_pair(pair):
        a, b = pair
        return a + 1, b + 1

    report.extend([
        "", "## selection", f"- method: {method}", f"- {reason}",
        f"- status: {status}", "- verifier: accepted (bijection + element match)", f"- raw mapping: {proposal}", f"- chosen mapping: {best.mapping}",
        f"- changed assignments: {sum(a != b for a, b in zip(proposal, best.mapping))}",
        f"- verified candidates: {len(evaluated)}", f"- source: {provenance}",
        f"- ambiguous: {ambiguous}, search truncated: {truncated}",
        f"- raw fit: heavy RMSD {raw.alignment['rmsd_heavy']}, all RMSD {raw.rmsd:.6f} A, "
        f"broken {[row_pair(pair) for pair in raw.broken_bonds]}, formed {[row_pair(pair) for pair in raw.formed_bonds]}",
        f"- selected fit: heavy RMSD {best.alignment['rmsd_heavy']}, all RMSD {best.rmsd:.6f} A",
        f"- metrics: rmsd={best.rmsd:.6f} broken={[row_pair(pair) for pair in best.broken_bonds]} "
        f"formed={[row_pair(pair) for pair in best.formed_bonds]}",
        "- Bond changes and interpolation contacts use atom numbers starting at 1, as in the aligned XYZ and 3D view.",
        f"- bonds: reactant {reactant.bond_method}, product {product.bond_method}",
        "- Inferred connectivity omits bond order. Contact warnings apply to linear interpolation.",
        *(f"- warning: {warning}" for warning in warnings),
    ])
    if confidence is not None:
        report.append(f"- LLM self-assessment: {confidence}")
    report.extend(["", "## geometry", f"- alignment: {best.alignment['mode']}",
                   f"- maximum displacement: {best.max_displacement:.6f} A",
                   f"- minimum linear-interpolation distance: {best.min_lerp_distance} A"])
    for kind, details in best.bond_details.items():
        report.extend(f"- {kind} {item['type']} bond {row_pair(item['atoms'])}: "
                      f"{item['reactant_distance']:.4f} to {item['product_distance']:.4f} A"
                      for item in details)
    report.extend(f"- {item['type']} {row_pair(item['atoms'])}: {item['distance']:.4f} A at t={item['t']:.3f}"
                  for item in best.contacts)
    if all(candidate is not best for candidate in top):
        top[-1] = best
    metadata = {
        "index_base": 0, "distance_unit": "angstrom", "raw_mapping": proposal,
        "llm_confidence": confidence, "selected_method": method, "selection_reason": reason,
        "mapping_corrected": corrected, "ambiguous": ambiguous, "search_truncated": truncated,
        "validation_status": status, "provenance": provenance, "warnings": warnings,
        "bond_methods": {"reactant": reactant.bond_method, "product": product.bond_method},
        "evaluated_candidates": len(evaluated), "graph_maps_examined": graph_maps,
        "search_limits": {"max_graph_maps": max_maps, "seconds": search_seconds,
                          "ambiguity_tolerance": ambiguity_tolerance, "numeric_tie": 1e-6},
        "search_seconds": perf_counter() - start,
    }
    result = MappingResult(reactant, reordered, best.mapping, best, top, report, metadata, raw)
    if out_dir is not None:
        result.write(out_dir)
        for name, mol in (("reactant_original.xyz", reactant), ("product_original.xyz", product)):
            (Path(out_dir) / name).write_text(write_xyz(mol, name), encoding="utf-8")
    return result


def map_atoms(
    reactant_src: str | Path | bytes | Molecule,
    product_src: str | Path | bytes | Molecule,
    *,
    out_dir: str | Path | None = None,
    llm: LLMProvider | None = None,
    model: str | None = None,
    api_key: str | None = None,
    max_maps: int = 256,
    search_seconds: float = 5.0,
    ambiguity_tolerance: float = 0.02,
    cancelled=None,
) -> MappingResult:
    key = (api_key or "").strip()
    if llm is None and not key:
        raise ValueError("A personal Polza API key is required")
    if len(key) > 4096 or any(not 33 <= ord(char) <= 126 for char in key):
        raise ValueError("Invalid Polza API key format")

    report: list[str] = ["# atom-mapper report", ""]

    reactant = _load(reactant_src)
    product = _load(product_src)
    report.append("## parse")
    report.append(f"- reactant atoms: {reactant.n_atoms}, formula: {reactant.formula()}")
    report.append(f"- product atoms: {product.n_atoms}, formula: {product.formula()}")
    assert_same_composition(reactant, product)

    reactant = assign_bonds(reactant)
    product = assign_bonds(product)
    report.append("")
    report.append("## bonds")
    report.append(f"- reactant bonds: {len(reactant.bonds)}")
    report.append(f"- product bonds: {len(product.bonds)}")

    reactant_view = normalize_molecule(reactant)
    product_view = normalize_molecule(product)
    report.append("")
    report.append("## normalize")
    report.append("- centered + principal-axis orientation for LLM input")
    report.append("- original geometries kept for NEB output / Kabsch")

    cfg = LLMConfig.from_env()
    if model:
        cfg = replace(cfg, model=model)
    cfg = replace(cfg, api_key=key)
    provider = llm or make_llm_provider(cfg)
    report.append("")
    report.append("## selection")
    report.append(f"- method: LLM ({cfg.provider}/{cfg.model})")

    answer: dict = {}
    mapping: list[int] = []
    last_reason = ""
    max_attempts = max(2, cfg.max_retries)
    verified = None
    for attempt in range(max_attempts):
        if cancelled is not None and cancelled():
            raise InterruptedError("mapping cancelled")
        if attempt == 0:
            user = build_user_prompt(reactant_view, product_view, compact=False)
        else:
            user = build_repair_prompt(
                reactant_view,
                product_view,
                bad_mapping=mapping,
                reason=last_reason,
                compact=False,
            )
            report.append(f"- retry {attempt}: feeding verifier error back to LLM")

        answer = provider.chat_json(
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
            schema=RESPONSE_SCHEMA,
        )
        report.append(f"- llm raw (attempt {attempt + 1}): {answer}")
        mapping = answer.get("mapping") if isinstance(answer, dict) else None
        verified = verify_llm_mapping(reactant, product, mapping, evaluate=False)
        if verified.ok:
            break
        last_reason = verified.reason
        report.append(f"- verifier rejected: {last_reason}")

    if verified is None or not verified.ok:
        raise ValueError(f"LLM mapping rejected: {last_reason or 'unknown'}")
    return _postprocess(reactant, product, mapping, answer.get("confidence"), report, out_dir,
                        provenance="automatic", max_maps=max_maps, search_seconds=search_seconds,
                        ambiguity_tolerance=ambiguity_tolerance, cancelled=cancelled)


@dataclass
class ManualPrepResult:
    reactant_norm: Molecule
    product_norm: Molecule
    prompt: str
    report_lines: list[str]

    def write(self, out_dir: str | Path) -> dict[str, Path]:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        paths = {
            "reactant_norm.xyz": out / "reactant_norm.xyz",
            "product_norm.xyz": out / "product_norm.xyz",
            "prompt.txt": out / "prompt.txt",
            "report.md": out / "report.md",
        }
        paths["reactant_norm.xyz"].write_text(
            write_xyz(self.reactant_norm, "reactant normalized"), encoding="utf-8"
        )
        paths["product_norm.xyz"].write_text(
            write_xyz(self.product_norm, "product normalized"), encoding="utf-8"
        )
        paths["prompt.txt"].write_text(self.prompt, encoding="utf-8")
        paths["report.md"].write_text("\n".join(self.report_lines) + "\n", encoding="utf-8")
        return paths


def prepare_manual(
    reactant_src: str | Path | bytes | Molecule,
    product_src: str | Path | bytes | Molecule,
    *,
    out_dir: str | Path | None = None,
) -> ManualPrepResult:
    report = ["# atom-mapper report", "", "## parse"]
    reactant = _load(reactant_src)
    product = _load(product_src)
    report.append(f"- reactant atoms: {reactant.n_atoms}, formula: {reactant.formula()}")
    report.append(f"- product atoms: {product.n_atoms}, formula: {product.formula()}")
    assert_same_composition(reactant, product)

    reactant = assign_bonds(reactant)
    product = assign_bonds(product)
    report.append("")
    report.append("## bonds")
    report.append(f"- reactant bonds: {len(reactant.bonds)}")
    report.append(f"- product bonds: {len(product.bonds)}")

    reactant_norm = normalize_molecule(reactant)
    product_norm = normalize_molecule(product)
    report.append("")
    report.append("## normalize")
    report.append("- method: manual prep (normalize only, no mapping)")
    report.append("- download reactant_norm.xyz, product_norm.xyz, prompt.txt")
    report.append("- send them to your chat model, then upload mapping.json, reactant_mapped.xyz and product_mapped.xyz")

    result = ManualPrepResult(
        reactant_norm=reactant_norm,
        product_norm=product_norm,
        prompt=MANUAL_CHAT_PROMPT.strip() + "\n\n" + build_user_prompt(reactant_norm, product_norm, compact=True) + "\n",
        report_lines=report,
    )
    if out_dir is not None:
        result.write(out_dir)
    return result


def report_from_mapping_files(
    reactant_src: str | Path | bytes | Molecule,
    product_src: str | Path | bytes | Molecule,
    mapping_src: str | Path | bytes | dict,
    *,
    out_dir: str | Path | None = None,
    source_format: str = "raw",
    provenance: str | None = None,
    preferred: list[int] | None = None,
    max_maps: int = 256,
    search_seconds: float = 5.0,
    ambiguity_tolerance: float = 0.02,
    cancelled=None,
) -> MappingResult:
    reactant, product = _load(reactant_src), _load(product_src)
    assert_same_composition(reactant, product)
    if isinstance(mapping_src, dict):
        payload = mapping_src
    elif isinstance(mapping_src, Path):
        payload = json.loads(mapping_src.read_text(encoding="utf-8-sig"))
    elif isinstance(mapping_src, str) and not mapping_src.lstrip().startswith(("{", "[")):
        payload = json.loads(Path(mapping_src).read_text(encoding="utf-8-sig"))
    else:
        payload = json.loads(mapping_src.decode("utf-8-sig") if isinstance(mapping_src, bytes) else mapping_src)
    if not isinstance(payload, dict) or type(payload.get("index_base", 0)) is not int or payload.get("index_base", 0) != 0:
        raise ValueError("expected a mapping JSON object with zero-based indices")
    reported = payload.get("mapping")
    if source_format == "already_mapped":
        order = list(range(reactant.n_atoms))
        if not verify_llm_mapping(reactant, product, order, evaluate=False).ok:
            raise ValueError("already_mapped requires matching element order in both files")
        check = verify_permutation(reported, reactant.n_atoms)
        if not check.ok:
            raise ValueError(f"imported mapping rejected: {check.reason}")
        inverse = [0] * len(order)
        for i, j in enumerate(reported):
            inverse[j] = i
        product = product.reorder(inverse)
        provenance = "already_mapped; product order reconstructed from supplied mapping"
    elif source_format != "raw":
        raise ValueError("source_format must be raw or already_mapped")
    report = ["# atom-mapper report", "", "## parse",
              f"- reactant atoms: {reactant.n_atoms}, formula: {reactant.formula()}"]
    return _postprocess(assign_bonds(reactant), assign_bonds(product), reported,
                        payload.get("llm_confidence", payload.get("confidence")), report, out_dir,
                        provenance=provenance or "manual raw", preferred=preferred, max_maps=max_maps,
                        search_seconds=search_seconds, ambiguity_tolerance=ambiguity_tolerance,
                        cancelled=cancelled)
