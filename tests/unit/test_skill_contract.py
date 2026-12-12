from __future__ import annotations

import shlex
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[2] / "skills" / "waapi-skill"


def doc_text(*relative_paths: str) -> str:
    return "\n".join((SKILL_ROOT / path).read_text(encoding="utf-8") for path in relative_paths)


def test_skill_contract_documents_fixed_runner_and_supported_versions() -> None:
    from tests.unit.test_waapi_gateway import waapi_gateway

    text = doc_text("SKILL.md")
    fixed_commands = text.split("## Fixed gateway commands", 1)[1]
    examples = fixed_commands.split("```bash\n", 1)[1].split("```", 1)[0].splitlines()
    parser = waapi_gateway.build_parser()

    for arguments in (
        "status",
        "config-show",
        "buses",
        "selected",
        "operations",
        "query-object --kind sound-sfx --include volume-db --max-results 100",
        "metadata types",
    ):
        example = f"python scripts/run.py gateway.py {arguments}"
        assert example in examples, example
        argv = shlex.split(example)
        assert parser.parse_args(argv[3:]).command == argv[3], example
    for version in ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"):
        assert f"`{version}`" in text


def test_skill_contract_documents_gateway_inputs_outputs_and_failure_boundary() -> None:
    text = doc_text("SKILL.md", "references/waapi-query.md")

    for required in ("<uri>", "request-schema", "typed-call", "--timeout", "--apply", "read_only"):
        assert required in text
    for required in ("API_NOT_FOUND", "MANIFEST_NOT_FOUND", "TRANSACTION_REQUIRED", "unsupported_by_skill_interface"):
        assert required in text


def test_skill_contract_requires_confirmation_before_retargeting_invalid_parent() -> None:
    text = doc_text("references/waapi-operate.md")

    assert "not a valid direct writable parent" in text
    assert "do not silently retarget the mutation" in text
    assert "ask the user to confirm the intended writable child container" in text


def test_operate_contract_preserves_posix_wwise_path_backslashes() -> None:
    text = doc_text("references/waapi-operate.md")

    assert "POSIX: single-quote Wwise paths" in text
    assert "to preserve backslashes" in text
    assert "`audio_file` requires supplied absolute path" in text
    assert "no traversal/relocation" in text


def test_operate_contract_binds_single_object_metadata_to_the_exact_owner() -> None:
    text = doc_text("references/waapi-operate.md")

    assert "Use `by_path_segments` or `by_id`" in text
    assert "Bind the exact existing owner" in text
    assert "`draft-check` revalidates scope, token, dependencies, and value" in text
