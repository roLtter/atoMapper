import json
from time import monotonic

import numpy as np
import pytest
from scipy.spatial.distance import pdist
from scipy.spatial.transform import Rotation

from mapper.__main__ import main
from mapper.bonds import assign_bonds
from mapper.fixtures import proton_transfer_pair
from mapper.molecule import Molecule
from mapper.pipeline import map_atoms, prepare_manual, report_from_mapping_files
from mapper.xyz import parse_xyz, write_xyz
from tests.helpers import FakeLLM, cyclohexanone_conformers


def xyz(mol):
    return write_xyz(mol).encode()


def independent_fit(ref, moving):
    ref_centered = ref - ref.mean(axis=0)
    mov_centered = moving - moving.mean(axis=0)
    rotation, _ = Rotation.align_vectors(ref_centered, mov_centered)
    return rotation.apply(moving - moving.mean(axis=0)) + ref.mean(axis=0)


def rmsd(a, b):
    return np.sqrt(np.mean(np.sum((a - b) ** 2, axis=1)))


def shuffled(mol, rng):
    permutation = rng.permutation(mol.n_atoms)
    result = mol.reorder(permutation.tolist())
    result.coords = Rotation.random(random_state=rng).apply(result.coords) + rng.normal(size=3) * 10
    return result, permutation


def shuffled_pair(reactant, product, seed, wrong=None):
    rng = np.random.default_rng(seed)
    reactant, r_order = shuffled(reactant, rng)
    product, p_order = shuffled(product, rng)
    inverse = np.argsort(p_order)
    return reactant, product, inverse[r_order].tolist(), (
        inverse[np.asarray(wrong)[r_order]].tolist() if wrong is not None else None
    )


def conformation_pair():
    chair, _, _ = cyclohexanone_conformers()
    reverse_ring = [0, 1, 6, 5, 4, 3, 2, 15, 16, 14, 13, 12, 11, 10, 9, 7, 8]
    heavy = chair.heavy_indices()
    flipped = chair.coords[reverse_ring]
    center = flipped[heavy].mean(axis=0)
    rotation, _ = Rotation.align_vectors(chair.coords[heavy] - chair.coords[heavy].mean(axis=0),
                                         flipped[heavy] - center)
    flipped = rotation.apply(flipped - center) + chair.coords[heavy].mean(axis=0)
    other = chair.copy()
    # Deform the ring toward its alternative pucker. Keep C-H lengths while
    # tilting the local C-H directions, which makes the competing fit attractive.
    other.coords[heavy] = 0.6 * chair.coords[heavy] + 0.4 * flipped[heavy]
    for i, j in chair.bonds:
        if chair.symbols[j] == "H":
            initial = chair.coords[j] - chair.coords[i]
            direction = 0.25 * initial + 0.75 * (flipped[j] - flipped[i])
            other.coords[j] = other.coords[i] + direction * np.linalg.norm(initial) / np.linalg.norm(direction)
    assert assign_bonds(parse_xyz(xyz(other))).bonds == chair.bonds
    return chair, other, reverse_ring


def check_exports(path, reactant, product, expected):
    result = json.loads((path / "mapping.json").read_text())
    r = parse_xyz(path / "reactant_mapped.xyz")
    p = parse_xyz(path / "product_mapped.xyz")
    assert result["mapping"] == expected
    assert sorted(expected) == list(range(reactant.n_atoms))
    assert p.symbols == r.symbols == reactant.symbols
    transform = result["alignment"]
    rotation = np.array(transform["rotation"])
    assert np.linalg.det(rotation) == pytest.approx(1, abs=1e-10)
    np.testing.assert_allclose(rotation @ rotation.T, np.eye(3), atol=1e-10)
    np.testing.assert_allclose(r.coords, reactant.coords, atol=1e-6, rtol=0)
    np.testing.assert_allclose(p.coords, product.coords[expected] @ rotation.T + transform["translation"], atol=1e-6, rtol=0)
    np.testing.assert_allclose(pdist(reactant.coords), pdist(r.coords), atol=1e-6, rtol=0)
    np.testing.assert_allclose(pdist(product.coords[expected]), pdist(p.coords), atol=1e-6, rtol=0)
    assert result["rmsd"] == pytest.approx(rmsd(r.coords, p.coords), abs=1e-6)
    for indices, key in ((r.heavy_indices(), "rmsd_heavy"),
                         ([i for i, s in enumerate(r.symbols) if s == "H"], "rmsd_H")):
        if indices:
            assert transform[key] == pytest.approx(rmsd(r.coords[indices], p.coords[indices]), abs=1e-6)
        else:
            assert transform[key] is None
    return result


@pytest.mark.parametrize("seed", [11, 47, 127])
def test_conformation_corrects_symmetry_against_all_atom_fit(seed, tmp_path):
    chair, other, reverse = conformation_pair()
    r, p, expected, wrong = shuffled_pair(chair, other, seed, reverse)
    assert rmsd(r.coords, independent_fit(r.coords, p.coords[wrong])) < rmsd(
        r.coords, independent_fit(r.coords, p.coords[expected]))
    result = map_atoms(xyz(r), xyz(p), llm=FakeLLM({"mapping": wrong}), out_dir=tmp_path)
    assert result.metrics.n_bond_changes == result.raw_metrics.n_bond_changes == 0
    assert result.metrics.alignment["rmsd_heavy"] < result.raw_metrics.alignment["rmsd_heavy"]
    payload = check_exports(tmp_path, r, p, expected)
    assert payload["raw_mapping"] == wrong
    assert payload["mapping_corrected"]
    assert payload["graph_maps_examined"] == 2


def test_rigid_transform_and_permutation(tmp_path):
    chair, _, _ = cyclohexanone_conformers()
    r, p, expected, _ = shuffled_pair(chair, chair, 717)
    result = map_atoms(xyz(r), xyz(p), llm=FakeLLM({"mapping": expected}), out_dir=tmp_path)
    assert result.metrics.rmsd < 1e-5
    assert result.metrics.n_bond_changes == 0
    check_exports(tmp_path, r, p, expected)


def test_manual_and_cli_use_original_rows(tmp_path, monkeypatch):
    chair, other, reverse = conformation_pair()
    r, p, expected, wrong = shuffled_pair(chair, other, 11, reverse)
    r_path, p_path, m_path = (tmp_path / name for name in ("r.xyz", "p.xyz", "m.json"))
    r_path.write_bytes(xyz(r))
    p_path.write_bytes(xyz(p))
    m_path.write_text(json.dumps({"mapping": wrong}))
    prep = prepare_manual(r_path, p_path)
    for norm, mol in ((prep.reactant_norm, r), (prep.product_norm, p)):
        assert norm.symbols == mol.symbols
        np.testing.assert_allclose(pdist(norm.coords), pdist(mol.coords), atol=1e-10)
    r_path.write_bytes(xyz(prep.reactant_norm))
    p_path.write_bytes(xyz(prep.product_norm.reorder(wrong)))
    monkeypatch.setattr("sys.argv", ["mapper", "import", str(r_path), str(p_path), str(m_path), "--out", str(tmp_path)])
    main()
    check_exports(tmp_path, prep.reactant_norm, prep.product_norm, expected)
    if r.symbols != p.symbols:
        with pytest.raises(ValueError, match="matching element order"):
            report_from_mapping_files(xyz(r), xyz(p), {"mapping": wrong}, source_format="already_mapped")


def test_worker_chat_file_import_and_mock_automatic(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from mapper import api

    chair, other, reverse = conformation_pair()
    r, p, expected, wrong = shuffled_pair(chair, other, 47, reverse)
    monkeypatch.setattr("mapper.pipeline.make_llm_provider", lambda cfg: FakeLLM({"mapping": wrong}))
    monkeypatch.setattr(api.tempfile, "mkdtemp", lambda prefix: str(tmp_path / prefix))
    client = TestClient(api.app)
    uploads = {"reactant": ("r.xyz", xyz(r)), "product": ("p.xyz", xyz(p))}

    response = client.post("/map", files=uploads, data={"api_key": "test-key"})
    assert response.status_code == 200, response.text
    assert response.json()["mapping"] == expected
    check_exports(tmp_path / f"atom-mapper-{response.json()['job_id']}-", r, p, expected)

    response = client.post("/normalize", files=uploads)
    assert response.status_code == 200, response.text
    url = f"/jobs/{response.json()['job_id']}/files/"
    prompt = client.get(url + "prompt.txt").text
    for name in ("mapping.json", "reactant_mapped.xyz", "product_mapped.xyz"):
        assert name in prompt
    assert "exclusively of exactly these three downloadable files" in prompt
    assert "Leave the message body empty" in prompt
    assert "Do not attach any additional files" in prompt
    r_norm = client.get(url + "reactant_norm.xyz").content
    p_norm = client.get(url + "product_norm.xyz").content
    # Simulate the chat copying XYZ lines without changing their coordinate text.
    product_lines = p_norm.splitlines(keepends=True)
    chat_product = b"".join([*product_lines[:2], *(product_lines[j + 2] for j in wrong)])
    files = {
        "mapping": ("mapping.json", json.dumps({"mapping": wrong, "index_base": 0})),
        "reactant": ("reactant_mapped.xyz", r_norm),
        "product": ("product_mapped.xyz", chat_product),
    }
    assert client.post("/from-mapping", files={"mapping": files["mapping"]}).status_code == 422
    assert client.post("/from-mapping", files=files, data={"source_format": "raw"}).status_code == 400
    assert client.post("/from-mapping", files={**files, "product": ("product_mapped.xyz", p_norm)}).status_code == 400
    response = client.post("/from-mapping", files=files)
    assert response.status_code == 200, response.text
    assert response.json()["mapping"] == expected
    path = tmp_path / f"atom-mapper-{response.json()['job_id']}-"
    result = check_exports(path, parse_xyz(r_norm), parse_xyz(p_norm), expected)
    assert result["mapping_corrected"]
    assert result["raw_mapping"] == wrong
    assert result["provenance"].startswith("already_mapped")


def test_candidate_order_stays_the_same_when_user_selects(tmp_path):
    chair, other, reverse = conformation_pair()
    r, p, _, wrong = shuffled_pair(chair, other, 11, reverse)
    result = report_from_mapping_files(r, p, {"mapping": wrong}, out_dir=tmp_path)
    before = [c.mapping for c in result.candidates]
    assert before[0] == result.mapping
    chosen = before[2]
    selected = report_from_mapping_files(r, p, {"mapping": wrong}, preferred=chosen)
    assert selected.mapping == chosen
    assert [c.mapping for c in selected.candidates] == before


def test_worker_requires_request_key_and_hides_proxy_configuration(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from mapper import api

    received = []

    def provider(config):
        received.append(config.api_key)
        return FakeLLM({"mapping": [0]})

    monkeypatch.setattr("mapper.pipeline.make_llm_provider", provider)
    monkeypatch.setattr(api, "_load_dotenv", lambda: None)
    monkeypatch.setattr(api.tempfile, "mkdtemp", lambda prefix: str(tmp_path / prefix))
    monkeypatch.setenv("POLZA_API_KEY", "unused-server-key")
    monkeypatch.setenv("LLM_API_KEY", "unused-legacy-key")
    monkeypatch.setenv("LLM_HTTP_PROXY", "http://proxy-user:proxy-password@localhost:9999")
    client = TestClient(api.app)
    xyz_file = ("h.xyz", b"1\n\nH 0 0 0\n")
    files = {"reactant": xyz_file, "product": xyz_file}
    assert client.get("/llm").json() == {"api_key_required": True}
    assert client.post("/map", files=files).status_code == 400
    assert client.post("/map", files=files, data={"api_key": "   "}).status_code == 400
    assert client.post("/map", files=files, data={"api_key": "not\na-token"}).status_code == 400
    assert received == []

    for key in ("first-test-key", "second-test-key"):
        response = client.post("/map", files=files, data={"api_key": key})
        assert response.status_code == 200
        assert key not in response.text
    assert received == ["first-test-key", "second-test-key"]
    assert client.post("/normalize", files=files).status_code == 200


def bond_formation_pair(element):
    symbols = ["C", "H", "H", element, "H", "H", "O", "H", "H", "O", "H", "H"]
    coords = np.array([[0, 0, 0], [-.6, .9, 0], [-.6, -.9, 0],
                       [3.2, 0, 0], [3.75, .85, 0], [3.75, -.85, 0],
                       [0, 5, 0], [-.4, 5, .9], [.97, 5, 0],
                       [2.7, 5, 0], [3.05, 5, .89], [3.05, 5, -.89]])
    r = Molecule(symbols, coords)
    p = r.copy()
    p.coords[3:6, 0] -= 1.7
    p.coords[8, 0] = 1.73
    return r, p


@pytest.mark.parametrize("element", ["N", "C", "O"])
def test_reaction_exact_bond_changes_and_migrating_hydrogen(element, tmp_path):
    if element == "O":
        reactant, swapped, original = proton_transfer_pair()
        product = swapped.reorder(original)
        broken, formed = [(4, 6)], [(0, 6)]
    else:
        reactant, product = bond_formation_pair(element)
        broken, formed = [(6, 8)], [(3, 0), (9, 8)]
    r, p, expected, _ = shuffled_pair(reactant, product, 23)
    # Derive bond labels from the independently reproduced reactant permutation.
    _, r_order = shuffled(reactant, np.random.default_rng(23))
    inv = np.argsort(r_order)

    def remap(bonds):
        return sorted(sorted((int(inv[i]), int(inv[j]))) for i, j in bonds)

    result = map_atoms(xyz(r), xyz(p), llm=FakeLLM({"mapping": expected}), out_dir=tmp_path)
    payload = check_exports(tmp_path, r, p, expected)
    assert payload["broken_bonds"] == remap(broken)
    assert payload["formed_bonds"] == remap(formed)
    assert payload["index_base"] == 0
    broken_rows = [(i + 1, j + 1) for i, j in remap(broken)]
    formed_rows = [(i + 1, j + 1) for i, j in remap(formed)]
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert f"broken={broken_rows} formed={formed_rows}" in report
    assert result.metadata["selected_method"] == "llm_reaction"


@pytest.mark.parametrize(("mapping", "error"), [
    ([0, 0], "bijection"), ([0, -1], "outside"), ([0, 2], "outside"),
    ([0], "length"), ([0, 1.0], "integers"), ([0, True], "integers"),
    ([0, "1"], "integers"), ([1, 0], "element mismatch"),
    ({"0": 0, "1": 1}, "JSON list"),
])
def test_strict_mapping(mapping, error):
    mol = Molecule(["C", "O"], [[0, 0, 0], [1.2, 0, 0]])
    with pytest.raises(ValueError, match=error):
        report_from_mapping_files(mol, mol, {"mapping": mapping})


def test_ambiguous_all_h_and_budget(tmp_path):
    h2 = Molecule(["H", "H"], [[0, 0, 0], [.74, 0, 0]], {(0, 1)})
    a = report_from_mapping_files(h2, h2, {"mapping": [1, 0]}, out_dir=tmp_path)
    b = report_from_mapping_files(h2, h2, {"mapping": [0, 1]})
    assert a.mapping == b.mapping == [0, 1]
    assert a.metadata["ambiguous"]
    check_exports(tmp_path, h2, h2, [0, 1])
    atoms = Molecule(["He"] * 100, [[4 * i, 0, 0] for i in range(100)])
    start = monotonic()
    result = report_from_mapping_files(atoms, atoms, {"mapping": list(range(100))}, max_maps=4)
    assert result.metadata["search_truncated"]
    assert result.metadata["graph_maps_examined"] == 4
    assert monotonic() - start < 5
    with pytest.raises(InterruptedError):
        report_from_mapping_files(atoms, atoms, {"mapping": list(range(100))}, cancelled=lambda: True)


def test_same_element_upload_applies_explicit_source_order():
    mol = Molecule(["C"] * 4, [[0, 0, 0], [1.5, 0, 0], [2.8, .7, 0], [3.9, .8, .9]])
    p, order = shuffled(mol, np.random.default_rng(17))
    true = np.argsort(order).tolist()
    a = report_from_mapping_files(xyz(mol), xyz(p), {"mapping": true})
    b = report_from_mapping_files(xyz(mol), xyz(p.reorder(true)), {"mapping": true}, source_format="already_mapped")
    assert a.mapping == b.mapping == true
    assert a.metrics.rmsd == pytest.approx(0, abs=1e-10)
    assert b.metrics.rmsd == pytest.approx(0, abs=1e-10)


def test_mirror_keeps_proper_rotation(tmp_path):
    mol = Molecule(["C", "N", "O", "F"], [[0, 0, 0], [1.4, 0, 0], [0, 1.4, 0], [0, 0, 1.4]])
    mirror = mol.copy()
    mirror.coords[:, 2] *= -1
    expected = list(range(4))
    result = report_from_mapping_files(mol, mirror, {"mapping": expected}, out_dir=tmp_path)
    assert result.metrics.rmsd > 0.1
    check_exports(tmp_path, mol, mirror, expected)


def test_one_atom_linear_and_exact_interpolation(tmp_path):
    from mapper.metrics import min_distance_along_lerp

    mono = Molecule(["He"], [[2, 1, 0]])
    moved = Molecule(["He"], [[7, 5, 3]])
    result = report_from_mapping_files(mono, moved, {"mapping": [0]}, out_dir=tmp_path)
    assert result.metrics.min_lerp_distance is None
    check_exports(tmp_path, mono, moved, [0])
    line = Molecule(["O", "C", "O"], [[-1.2, 0, 0], [0, 0, 0], [1.2, 0, 0]], {(0, 1), (1, 2)})
    product, order = shuffled(line, np.random.default_rng(16))
    mapped = report_from_mapping_files(line, product, {"mapping": np.argsort(order).tolist()})
    assert mapped.metrics.alignment["mode"] == "all_atom_fallback"
    assert mapped.metrics.rmsd < 1e-10
    start = np.array([[0, 0, 0], [1, 0, 0]])
    end = np.array([[0, 0, 0], [-3, 0, 0]])
    assert min_distance_along_lerp(start, end) == 0


def test_bad_xyz_and_bounded_llm_repair():
    with pytest.raises(ValueError, match="NaN/Inf"):
        parse_xyz(b"1\n\nH nan 0 0\n")
    with pytest.raises(ValueError, match="unexpected"):
        parse_xyz(b"1\n\nH 0 0 0\nH 0 0 1\n")
    with pytest.raises(ValueError, match="formula mismatch"):
        report_from_mapping_files(b"1\n\nH 0 0 0\n", b"1\n\nO 0 0 0\n", {"mapping": [0]})

    class RepairLLM:
        responses = iter([{"mapping": [False]}, {"mapping": [0]}])
        calls = 0

        def chat_json(self, messages, *, schema=None):
            if self.calls:
                assert "mapping indices must be integers" in messages[-1]["content"]
            self.calls += 1
            return next(self.responses)

    llm = RepairLLM()
    h = b"1\n\nH 0 0 0\n"
    assert map_atoms(h, h, llm=llm).mapping == [0]
    assert llm.calls == 2
