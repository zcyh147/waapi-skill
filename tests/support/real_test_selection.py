"""Independent launcher expectations for the default Destructive selection."""


_GATEWAY_TESTS = (
    "tests/destructive/test_gateway_transaction_matrix.py::test_gateway_transaction_object_lifecycle_across_selected_version",
    "tests/destructive/test_gateway_transaction_matrix.py::test_gateway_wait_topic_matches_runner_owned_object_create_and_unsubscribes",
    "tests/destructive/test_gateway_workflow_transaction_matrix.py::test_closed_gateway_workflows_across_selected_version",
)

EXPECTED_DESTRUCTIVE_TEST_NODES = {
    "2021.1": (*_GATEWAY_TESTS,
               "tests/destructive/test_2021_1_project_mutation_sandbox.py::test_2021_undo_begin_end_group_records_supported_group_behavior_without_undo_uri"),
    "2022.1": (*_GATEWAY_TESTS,
               "tests/destructive/test_2022_project_mutation_sandbox.py::test_2022_undo_group_rolls_back_created_object_in_per_test_sandbox"),
    "2023.1": (*_GATEWAY_TESTS,
               "tests/destructive/test_2023_project_mutation_sandbox.py::test_2023_undo_group_rolls_back_created_object_in_per_test_sandbox"),
    "2024.1": (*_GATEWAY_TESTS,
               "tests/destructive/test_2024_project_mutation_sandbox.py::test_2024_undo_group_rolls_back_created_object_in_per_test_sandbox"),
    "2025.1": (*_GATEWAY_TESTS,
               "tests/destructive/test_2025_1_project_mutation_sandbox.py::test_2025_undo_group_rolls_back_created_object_in_per_test_sandbox"),
}
