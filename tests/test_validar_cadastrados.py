import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import validar_cadastrados as vc  # noqa: E402

VALID = """\
repositorio: acme/dados
glue_database: raw
"""


def write(folder, name, text):
    (folder / name).write_text(text, encoding="utf-8")


def test_minimal_file_is_valid(tmp_path):
    write(tmp_path, "origem.yaml", VALID)
    assert vc.check_folder(tmp_path) == []


def test_full_file_is_valid(tmp_path):
    write(tmp_path, "origem.yaml", VALID + "branch: main\nglue_database_visao: trusted\nglue_regiao: us-east-1\n"
          "tabela_prefixo: a_\nowner: x\ndomain: y\nclassification: internal\n")
    assert vc.check_folder(tmp_path) == []


def test_missing_required_fields(tmp_path):
    write(tmp_path, "origem.yaml", "repositorio: acme/dados\n")
    errors = vc.check_folder(tmp_path)
    assert any("glue_database" in e for e in errors)


def test_datazone_fields_are_optional_but_not_examples(tmp_path):
    write(tmp_path, "origem.yaml", VALID + "datazone_project: produtor\ndatazone_project_id: abc123\ndatazone_data_source_id: def456\n")
    assert vc.check_folder(tmp_path) == []
    write(tmp_path, "origem.yaml", VALID + "datazone_project_id: xxxxxxxxxxxxxx\n")
    assert any("valor de exemplo" in e for e in vc.check_folder(tmp_path))


def test_data_source_id_needs_a_project(tmp_path):
    write(tmp_path, "origem.yaml", VALID + "datazone_data_source_id: def456\n")
    assert any("exige datazone_project" in e for e in vc.check_folder(tmp_path))


def test_invalid_values(tmp_path):
    write(tmp_path, "origem.yaml", VALID.replace("acme/dados", "semdono") + "classification: secreto\nglue_regiao: brasil\n")
    errors = vc.check_folder(tmp_path)
    assert any("dono/repositorio" in e for e in errors)
    assert any("classification" in e for e in errors)
    assert any("glue_regiao" in e for e in errors)


def test_unknown_field_and_example_values(tmp_path):
    write(tmp_path, "origem.yaml", VALID + "datazone_project: xxxxxxxxxxxxxx\nextra: 1\n")
    errors = vc.check_folder(tmp_path)
    assert any("desconhecido: extra" in e for e in errors)
    assert any("valor de exemplo" in e for e in errors)


def test_file_name_is_the_origin_name(tmp_path):
    write(tmp_path, "Origem_Ruim.yaml", VALID)
    assert any("nome do arquivo" in e for e in vc.check_folder(tmp_path))


def test_same_repo_and_database_twice(tmp_path):
    write(tmp_path, "a.yaml", VALID)
    write(tmp_path, "b.yaml", VALID)
    assert any("mesmo repositório" in e for e in vc.check_folder(tmp_path))


def test_example_files_and_empty_folder_are_ignored(tmp_path):
    write(tmp_path, "modelo.yaml.example", "lixo: [")
    assert vc.check_folder(tmp_path) == []


def test_invalid_yaml_and_wrong_shape(tmp_path):
    write(tmp_path, "a.yaml", "x: [")
    write(tmp_path, "b.yaml", "- 1\n")
    errors = vc.check_folder(tmp_path)
    assert any("YAML inválido" in e for e in errors)
    assert any("mapa de campos" in e for e in errors)


def test_repository_cadastrados_folder_is_valid():
    assert vc.check_folder(Path(__file__).resolve().parents[1] / "cadastrados") == []
