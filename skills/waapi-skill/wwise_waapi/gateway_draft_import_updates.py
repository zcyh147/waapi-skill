"""Prepare atomic import declaration edits for the current Draft revision."""

from __future__ import annotations

from pathlib import Path

from .audio_import_business_contracts import AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS
from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import ExistingObjectTarget, NewDescendantTarget, business_repair
from .gateway_draft_values import _parse_audio_import_business_fields
from .gateway_errors import GatewayInputError


def import_batch_update(adapter, args, session):
    if adapter.family != "audio-import":
        raise GatewayInputError(
            "draft-declare-import-batch is available only for audio.import"
        )
    row_specs: dict[str, tuple[str, tuple[str, ...]]] = {}

    def add_row(
        declaration_id: str,
        form: str,
        values: tuple[str, ...],
    ) -> None:
        if declaration_id in row_specs:
            raise GatewayInputError(
                f"Import batch declaration id {declaration_id!r} was supplied twice"
            )
        row_specs[declaration_id] = (form, values)

    for declaration_id, parent_handle, name, kind in args.new_root_row:
        add_row(
            declaration_id,
            "new-root",
            (parent_handle, name, kind),
        )
    for declaration_id, parent_id, name, kind in args.new_child_row:
        add_row(
            declaration_id,
            "new-child",
            (parent_id, name, kind),
        )
    for declaration_id, parent_reference, name, kind in args.new_row:
        add_row(
            declaration_id,
            "new-auto",
            (parent_reference, name, kind),
        )
    for declaration_id, object_handle in args.existing_row:
        add_row(declaration_id, "existing", (object_handle,))

    row_order = [
        declaration_id
        for group in args.row_order
        for declaration_id in (
            group if isinstance(group, list) else [group]
        )
    ]
    if (
        len(row_order) != len(set(row_order))
        or set(row_order) != set(row_specs)
    ):
        raise GatewayInputError(
            "Import batch row order must name every supplied declaration exactly once"
        )
    if len(row_order) > AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS:
        raise GatewayInputError(
            "Import batch commands accept at most "
            f"{AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS} rows; append another "
            "bounded chunk with the next response revision"
        )
    available_parent_ids = {
        row.declaration_id for row in session.declarations
    } | set(row_specs)
    for declaration_id, (form, values) in tuple(row_specs.items()):
        if form != "new-auto":
            continue
        parent_reference, name, kind = values
        row_specs[declaration_id] = (
            (
                "new-child"
                if parent_reference in available_parent_ids
                else "new-root"
            ),
            (parent_reference, name, kind),
        )

    fields_by_id: dict[str, list[tuple[str, str]]] = {}
    field_values_by_id: dict[str, list[tuple[str, str]]] = {}
    switch_values: dict[str, str] = {}
    events: dict[str, tuple[str, str, str]] = {}
    for declaration_id, field_name, value in args.field:
        fields_by_id.setdefault(declaration_id, []).append(
            (field_name, value)
        )
    resolved_media_directory: Path | None = None
    if args.media_file and args.media_directory is None:
        prior_media_directories = {
            Path(str(row.fields["media_file"])).parent
            for row in session.declarations
            if "media_file" in row.fields
        }
        if len(prior_media_directories) != 1:
            raise GatewayInputError(
                "Import batch media files require one absolute media directory "
                "unless this Draft already has exactly one media directory"
            )
        resolved_media_directory = next(iter(prior_media_directories))
    if args.media_directory is not None and not args.media_file:
        raise GatewayInputError(
            "Import batch media directory requires at least one media file"
        )
    media_file_ids: set[str] = set()
    if args.media_file:
        media_directory = resolved_media_directory or Path(args.media_directory)
        if (
            not media_directory.is_absolute()
            or ".." in media_directory.parts
            or not media_directory.is_dir()
        ):
            raise GatewayInputError(
                "Import batch media directory must be one existing absolute directory without traversal"
            )
        for declaration_id, file_name in args.media_file:
            if (
                not file_name
                or file_name in {".", ".."}
                or "/" in file_name
                or "\\" in file_name
                or "\x00" in file_name
            ):
                raise GatewayInputError(
                    "Import batch media file name must be one leaf name without separators or traversal"
                )
            if declaration_id in media_file_ids:
                raise GatewayInputError(
                    f"Import batch media file for {declaration_id!r} was supplied twice"
                )
            if any(
                field_name == "media_file"
                for field_name, _value in fields_by_id.get(
                    declaration_id,
                    [],
                )
            ):
                raise GatewayInputError(
                    f"Import batch media file for {declaration_id!r} has two transports"
                )
            media_file_ids.add(declaration_id)
            fields_by_id.setdefault(declaration_id, []).append(
                ("media_file", str(media_directory / file_name))
            )
    for declaration_id, field_handle, value in args.field_value:
        field_values_by_id.setdefault(declaration_id, []).append(
            (field_handle, value)
        )
    for declaration_id, value in args.switch_value:
        if declaration_id in switch_values:
            raise GatewayInputError(
                f"Import batch Switch value for {declaration_id!r} was supplied twice"
            )
        switch_values[declaration_id] = value
    for declaration_id, parent_handle, name, action in args.event:
        if declaration_id in events:
            raise GatewayInputError(
                f"Import batch Event for {declaration_id!r} was supplied twice"
            )
        if action not in {"Play", "Stop", "Pause", "Resume", "Break", "Seek"}:
            raise GatewayInputError(
                f"Import batch Event action {action!r} is not supported"
            )
        events[declaration_id] = (parent_handle, name, action)

    supplied_fact_ids = (
        set(fields_by_id)
        | set(field_values_by_id)
        | set(switch_values)
        | set(events)
    )
    unknown_fact_ids = supplied_fact_ids - set(row_specs)
    if unknown_fact_ids:
        raise GatewayInputError(
            "Import batch fields reference an unknown declaration id"
        )

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = current
        for declaration_id in row_order:
            form, values = row_specs[declaration_id]
            event = events.get(declaration_id)
            fields = _parse_audio_import_business_fields(
                candidate,
                fields_by_id.get(declaration_id, []),
                switch_value=switch_values.get(declaration_id),
                allow_switch_value_pair=False,
                field_value_pairs=field_values_by_id.get(
                    declaration_id,
                    [],
                ),
                event_parent_handle=None if event is None else event[0],
                event_name=None if event is None else event[1],
                event_action=None if event is None else event[2],
            )
            if form == "new-root":
                parent_handle, name, kind = values
                target = NewDescendantTarget(
                    parent_handle=parent_handle,
                    name=name,
                    kind=kind,
                )
                candidate = candidate.with_new_declaration(
                    declaration_id=declaration_id,
                    target=target,
                    fields=fields,
                )
            elif form == "new-child":
                parent_id, name, kind = values
                parent_matches = [
                    row
                    for row in candidate.declarations
                    if row.declaration_id == parent_id
                ]
                if len(parent_matches) != 1:
                    raise business_repair(
                        "BATCH_PARENT_NOT_AVAILABLE",
                        field="parent_declaration_id",
                        draft_revision=current.revision,
                        action=(
                            "put each parent before its children in --row-order"
                        ),
                    )
                candidate = candidate.with_new_declaration(
                    declaration_id=declaration_id,
                    target=NewDescendantTarget(
                        parent_handle=parent_matches[0].result_handle,
                        name=name,
                        kind=kind,
                    ),
                    fields=fields,
                )
            else:
                (object_handle,) = values
                candidate = candidate.with_existing_declaration(
                    declaration_id=declaration_id,
                    target=ExistingObjectTarget(object_handle),
                    fields=fields,
                )
        adapter.materialize(candidate)
        return candidate

    event_type = "declaration.batch-added"
    return update, event_type


def add_media_update(adapter, args):
    media_row = {
        name: value
        for name, value in (
            ("media_file", args.media_file),
            ("inline_wav", args.inline_wav),
            ("kind", args.kind),
            ("language", args.language),
            ("originals_subfolder", args.originals_subfolder),
            ("add_to_source_control", args.media_add_to_source_control),
        )
        if value is not None
    }

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        matches = [
            row
            for row in current.declarations
            if row.declaration_id == args.declaration_id
        ]
        if len(matches) != 1:
            raise business_repair(
                "DECLARATION_NOT_AVAILABLE",
                field="declaration_id",
                draft_revision=current.revision,
                action="use one declaration id from the current task",
            )
        fields = dict(matches[0].fields)
        raw_media = fields.get("media_files", [])
        if not isinstance(raw_media, list):  # pragma: no cover - state invariant
            raise RuntimeError("business media_files state must be a list")
        fields["media_files"] = [*raw_media, media_row]
        candidate = current.revise_declaration(
            declaration_id=args.declaration_id,
            fields=fields,
        )
        adapter.materialize(candidate)
        return candidate

    event_type = "declaration.revised"
    return update, event_type
