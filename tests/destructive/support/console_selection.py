"""Process and version boundaries of the Console workflow fixture."""
from pathlib import Path

from tests.destructive.support import console_profiler_probe as probe
from tests.destructive.support.console_project_acceptance import NODE_CASES
from wwise_waapi.versions import SUPPORTED_WWISE_VERSION_KEYS


WORKFLOW = "tests/destructive/test_gateway_workflow_transaction_matrix.py"
FROM_2022 = ("2022.1", "2023.1", "2024.1", "2025.1")
FROM_2023 = ("2023.1", "2024.1", "2025.1")

CAPTURE_VERSIONS = {
    probe.NODE_NAME: ("2025.1",),
    probe.DIAGNOSTIC_NAME: ("2025.1",),
    probe.OLDER_NAME: ("2021.1", "2022.1", "2023.1", "2024.1"),
    probe.BATCH_NAME: SUPPORTED_WWISE_VERSION_KEYS,
    probe.ADDITIONAL_NAME: FROM_2023,
    probe.CONTROL_NAME: ("2025.1",),
}

# Project-owning CLI calls can terminate the current host. SoundBank generation
# here uses source_control and root_output_directory, both absent in 2021.1.
EXCLUSIVE = {
    **{name: (version,) for name, (_, version, _) in NODE_CASES.items()},
    **CAPTURE_VERSIONS,
    "test_cli_console_business_project_verify": FROM_2022,
    "test_cli_console_business_object_dump": SUPPORTED_WWISE_VERSION_KEYS,
    "test_soundcaster_dump_metadata_observation": ("2024.1",),
    "test_cli_console_media_id_file_observation": SUPPORTED_WWISE_VERSION_KEYS,
    "test_cli_console_media_id_migrated_project_acceptance": FROM_2023,
    "test_cli_console_business_soundbank_generate": FROM_2022,
    "test_cli_console_business_project_open_transition": FROM_2023,
    "test_exact_lua_file_business_drafts_preserve_source_and_loader_boundary": ("2023.1", "2025.1"),
}
# The inline probe calls Core only and does not take ownership of the host.
VERSION_ONLY = {"test_exact_inline_lua_is_result_schema_only_or_explicitly_host_blocked": ("2025.1",)}


def select_console_workflow(items, version, *, repo_root) -> bool:
    """Check all collected items and indicate whether to stage capture media."""
    conflicts = []
    capture = False
    for item in items:
        # Resolve the collected file independently of pytest's --rootdir.
        if Path(item.path).resolve() != repo_root / WORKFLOW:
            continue
        name = item.nodeid.partition("::")[2].partition("[")[0]
        versions = EXCLUSIVE.get(name) or VERSION_ONLY.get(name)
        if not versions:
            continue
        if version not in versions or (name in EXCLUSIVE and len(items) != 1):
            isolation = " in its own process" if name in EXCLUSIVE else ""
            conflicts.append(f"{item.nodeid} requires {', '.join(versions)}{isolation}")
        capture = name in CAPTURE_VERSIONS
    if conflicts:
        raise AssertionError(
            f"{'. '.join(conflicts)}. Selected Wwise {version!r} with {[item.nodeid for item in items]}"
        )
    return capture
