# SPDX-FileCopyrightText: 2025 CESNET z.s.p.o
# SPDX-License-Identifier: MIT

"""Extension preset for runtime module."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
from functools import cached_property
from importlib.metadata import distributions
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast, overload

from flask import Response, current_app, has_request_context
from flask_principal import PermissionDenied
from flask_resources import HTTPJSONException, create_error_handler
from flask_security.utils import login_user, logout_user
from invenio_accounts.proxies import current_datastore
from invenio_base.utils import entry_points
from invenio_db import db
from invenio_pidstore.errors import PIDDoesNotExistError
from invenio_pidstore.models import PersistentIdentifier
from invenio_records.api import Record as RecordBase
from invenio_records_resources.proxies import current_service_registry
from lxml.etree import fromstring
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from werkzeug.exceptions import HTTPException

from . import config
from .api import ExportRepresentation
from .errors import AuthExceptionGroup
from .resources.xml import XMLSerializer

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Generator, Iterable
    from uuid import UUID

    from flask import Flask
    from invenio_accounts.models import User
    from invenio_drafts_resources.records.api import Draft
    from invenio_records_resources.records.api import Record
    from invenio_records_resources.records.systemfields import IndexField
    from invenio_records_resources.services.base.service import Service
    from invenio_records_resources.services.files.service import FileService
    from invenio_records_resources.services.records import RecordService
    from lxml.etree import Element

    from oarepo_runtime.services.permission_explainer import PermissionExplainer

    from .api import Export, Model

log = logging.getLogger(__name__)


class AuthProvider(Protocol):
    """Protocol for registering authentication methods."""

    def before_request(self) -> User | None:
        """Attempt to authenticate the user. Return the user if successful, None otherwise."""
        ...

    def after_request(self, response: Response) -> Response | None:
        """Perform any post-request actions. Returns the response object."""
        ...


class OARepoRuntime:
    """OARepo base of invenio oarepo client."""

    def __init__(self, app: Flask | None = None):
        """Extension initialization."""
        if app:
            self.init_app(app)

    def init_app(self, app: Flask) -> None:
        """Flask application initialization."""
        self.app = app
        self.init_config(app)
        app.extensions["oarepo-runtime"] = self

        app.before_request(self.auth_before_request)
        app.after_request(self.auth_after_request)
        app.register_error_handler(
            AuthExceptionGroup,
            create_error_handler(
                lambda exc: HTTPJSONException(  # noqa ARG005
                    code=401,
                    description="Authentication failed.",
                )
            ),
        )

    def init_config(self, app: Flask) -> None:
        """Initialize the configuration for the extension."""
        app.config.setdefault("OAREPO_MODELS", {})
        for k, v in config.OAREPO_MODELS.items():
            if k not in app.config["OAREPO_MODELS"]:
                app.config["OAREPO_MODELS"][k] = v

    @property
    def models(self) -> dict[str, Model]:
        """Return the models registered in the extension."""
        return cast("dict[str, Model]", current_app.config["OAREPO_MODELS"])

    @property
    def rdm_models(self) -> Iterable[Model]:
        """Return the RDM models registered in the extension."""
        return [v for v in self.models.values() if v.records_alias_enabled]

    @cached_property
    def models_by_record_class(self) -> dict[type[Record], Model]:
        """Return a mapping of record classes to their models."""
        ret = {model.record_cls: model for model in self.models.values() if model.record_cls is not None}
        ret.update({model.draft_cls: model for model in self.models.values() if model.draft_cls is not None})
        return ret

    @cached_property
    def record_class_by_pid_type(self) -> dict[str, type[Record]]:
        """Return a mapping of PID types to their record classes."""
        ret: dict[str, type[Record]] = {}
        for model in self.models.values():
            pid_type = model.record_pid_type
            if pid_type is not None:
                ret[pid_type] = model.record_cls
        return ret

    @cached_property
    def draft_class_by_pid_type(self) -> dict[str, type[Draft]]:
        """Return a mapping of PID types to their draft classes."""
        ret: dict[str, type[Draft]] = {}
        for model in self.models.values():
            pid_type = model.draft_pid_type
            if pid_type is not None and model.draft_cls is not None:
                ret[pid_type] = model.draft_cls
        return ret

    @cached_property
    def model_by_pid_type(self) -> dict[str, Model]:
        """Return a mapping of PID types to their models."""
        ret: dict[str, Model] = {}
        for model in self.models.values():
            pid_type = model.record_pid_type
            if pid_type is not None:
                ret[pid_type] = model
            pid_type = model.draft_pid_type
            if pid_type is not None:
                ret[pid_type] = model
        return ret

    @cached_property
    def models_by_schema(self) -> dict[str, Model]:
        """Return a mapping of schemas to their models."""
        ret: dict[str, Model] = {}
        for model in self.models.values():
            if model.record_cls is not None:
                try:
                    ret[model.record_json_schema] = model
                except KeyError:  # pragma: no cover
                    continue
        return ret

    @cached_property
    def rdm_models_by_schema(self) -> dict[str, Model]:
        """Return a mapping of RDM schemas to their models."""
        return {schema: model for schema, model in self.models_by_schema.items() if model.records_alias_enabled}

    def find_pid_type_from_pid(self, pid_value: str) -> str:
        """Given a PID value, get its associated PID type.

        This method requires that there are no duplicities in the PID values
        across models.
        """
        return cast("str", self._filter_model_pid(pid_value=pid_value).pid_type)

    def find_pid_from_uuid(self, uuid: UUID) -> PersistentIdentifier:
        """Given an object UUID, get its associated PID."""
        return self._filter_model_pid(object_uuid=uuid)

    def _filter_model_pid(self, **filter_kwargs: Any) -> PersistentIdentifier:
        """Filter PIDs based on the provided criteria and return only one that matches.

        Select persistent identifiers from the DB and return the one that is associated
        with any service registered within oarepo_runtime. If no such PID exists,
        an error is raised.

        If the filter matches multiple services, an error is raised.
        """
        pids = db.session.query(PersistentIdentifier).filter_by(**filter_kwargs).all()

        filtered_pids = [pid for pid in pids if pid.pid_type in self.record_class_by_pid_type]
        if not filtered_pids:
            raise PIDDoesNotExistError(
                "unknown_pid",
                str(filter_kwargs),
                "The pid value/record uuid is not associated with any record.",
            )

        if len(filtered_pids) > 1:
            raise PIDDoesNotExistError(
                "unknown_pid",
                str(filter_kwargs),
                f"Multiple records found for pid value/record uuid: {filtered_pids}",
            )
        return filtered_pids[0]

    @property
    def services(self) -> dict[str, Service]:
        """Return the services registered in the extension."""
        _services = current_service_registry._services  # noqa: SLF001
        return cast("dict[str, Service]", _services)

    def get_record_service_for_record(self, record: Any) -> RecordService:
        """Retrieve the associated service for a given record."""
        if record is None:
            raise ValueError("Need to pass a record instance, got None")
        return self.get_record_service_for_record_class(type(record))

    def get_model_for_record(self, record: Any) -> Model:
        """Retrieve the associated service for a given record."""
        if record is None:
            raise ValueError("Need to pass a record instance, got None")
        return self.get_model_for_record_class(type(record))

    def get_file_service_for_record(self, record: Any) -> FileService | None:
        """Return the file service for the given record (draft or published)."""
        model = self.models_by_record_class.get(type(record))
        if not model:
            raise KeyError(f"No model found for record class '{type(record).__name__}'.")
        is_draft = getattr(record, "is_draft", False)
        if is_draft:
            return model.draft_file_service
        return model.file_service

    def get_record_service_for_record_class(self, record_cls: type[RecordBase]) -> RecordService:
        """Retrieve the service associated with a given record class."""
        return self.get_model_for_record_class(record_cls).service

    def get_model_for_record_class(self, record_cls: type[RecordBase]) -> Model:
        """Retrieve the service associated with a given record class."""
        for t in record_cls.mro():
            if t is RecordBase:
                break
            if t in self.models_by_record_class:
                return self.models_by_record_class[t]  # ty: ignore[invalid-argument-type]
        raise KeyError(f"No service found for record class '{record_cls.__name__}'.")

    @cached_property
    def published_indices(self) -> set[str]:
        """Return the set of published indices for RDM-compatible records only."""
        indices = set()
        for model in self.rdm_models:
            index_field: IndexField | None = getattr(model.record_cls, "index", None)
            if index_field is not None:
                indices.add(index_field.search_alias)
        return indices  # ty: ignore[invalid-explicit-return]

    @cached_property
    def draft_indices(self) -> set[str]:
        """Return the set of draft indices for RDM-compatible records only."""
        indices = set()
        for model in self.rdm_models:
            if model.draft_cls is not None:
                draft_index = getattr(model.draft_cls, "index", None)
                if draft_index is not None:
                    indices.add(draft_index.search_alias)
        return indices

    def get_export(
        self,
        record_dict: dict,
        export_code: str | None = None,
        export_mimetype: str | None = None,
    ) -> Export:
        """Get the export registered on the record's model by either its code or its mimetype.

        Raises:
            ValueError: Raised if both or none of `export_code` and `export_mimetype` are provided,
                or if no export is found.

        """
        model = self.models_by_schema[record_dict["$schema"]]
        if export_mimetype:
            if export_code is not None:
                raise ValueError("Only one of the parameters export_code/export_mimetype must be set, both are set")
            model_export = model.get_export_by_mimetype(mimetype=export_mimetype)
        elif export_code:
            model_export = model.get_export_by_code(code=export_code)
        else:
            raise ValueError("One of the parameters export_code/export_mimetype must be set, both are None")

        if model_export is None:
            raise ValueError("No export found for the given mimetype or code")
        return model_export

    @overload
    def get_export_from_serialized_record(
        self,
        record_dict: dict,
        representation: Literal[ExportRepresentation.RESPONSE],
        export_code: str | None = None,
        export_mimetype: str | None = None,
    ) -> tuple[Any, int, dict[str, str]]: ...

    @overload
    def get_export_from_serialized_record(
        self,
        record_dict: dict,
        representation: Literal[ExportRepresentation.DICTIONARY],
        export_code: str | None = None,
        export_mimetype: str | None = None,
    ) -> dict: ...

    @overload
    def get_export_from_serialized_record(
        self,
        record_dict: dict,
        representation: Literal[ExportRepresentation.XML],
        export_code: str | None = None,
        export_mimetype: str | None = None,
    ) -> Element: ...

    def get_export_from_serialized_record(
        self,
        record_dict: dict,
        representation: Literal[
            ExportRepresentation.RESPONSE,
            ExportRepresentation.DICTIONARY,
            ExportRepresentation.XML,
        ],
        export_code: str | None = None,
        export_mimetype: str | None = None,
    ):
        """Retrieve and prepare the export of a record item based on the specified parameters.

        This function processes the input `record_item` and converts it to the appropriate
        export format based on the `representation` and either `export_code` or `export_mimetype`.
        It ensures strict constraints on input validity and raises errors when conditions
        are violated.

        *** Please use `ExportEngine.export()` to get a dictionary representation of the exported record item.***

        Args:
            record_dict: The record item serialized as a dictionary
            representation: The desired output representation of the export. It must be one
                of the defined values of `ExportRepresentation`.
            export_code: The code representing the type of export to retrieve. Only one of
                `export_code` or `export_mimetype` should be provided.
            export_mimetype: The MIME type representing the type of export to retrieve. Only
                one of `export_code` or `export_mimetype` should be provided.

        Raises:
            ValueError: Raised if both `export_code` and `export_mimetype` are None.
            ValueError: Raised if both `export_code` and `export_mimetype` are provided
                simultaneously.
            ValueError: Raised if no export is found for the given `export_code` or
                `export_mimetype`.
            ValueError: Raised if the export is streaming and `representation` is not
                `ExportRepresentation.RESPONSE`.

        Returns:
            Union[Tuple[str, int, dict], dict, etree._Element]: Depending on the `representation`
            specified:
                - If `ExportRepresentation.RESPONSE`, returns a tuple with the serialized export,
                  HTTP status code (200), and the HTTP headers containing content type and
                  disposition.
                - If `ExportRepresentation.DICTIONARY`, returns a dictionary representation of
                  the exported record item.
                - If `ExportRepresentation.XML`, returns an XML element structure of the exported
                  record.

        """
        model_export = self.get_export(record_dict, export_code=export_code, export_mimetype=export_mimetype)

        if model_export.streaming and representation != ExportRepresentation.RESPONSE:
            raise ValueError(
                f"Export '{model_export.code}' is streaming and can only be produced "
                f"as ExportRepresentation.RESPONSE, not {representation}"
            )

        if representation == ExportRepresentation.XML and isinstance(model_export.serializer, XMLSerializer):
            # skip the string round trip if the serializer can produce an element directly
            return model_export.serializer.serialize_object_xml(record_dict)

        exported_record = model_export.serializer.serialize_object(record_dict)

        match representation:
            case ExportRepresentation.RESPONSE:
                filename = f"{record_dict['id']}{model_export.extension}"
                headers = {
                    "Content-Type": model_export.mimetype,
                    "Content-Disposition": f"attachment; filename={filename}",
                }
                return (exported_record, 200, headers)

            case ExportRepresentation.DICTIONARY:
                if isinstance(exported_record, str):
                    exported_record = json.loads(exported_record)
                return exported_record

            case ExportRepresentation.XML:
                return fromstring(exported_record)

            case _:
                raise ValueError(f"Unknown export representation: {representation}")

    @cached_property
    def auth_providers(self) -> list[AuthProvider]:
        """Return the authentication providers registered in the extension."""
        return [ep.load()() for ep in sorted(entry_points(group="oarepo.auth_providers"), key=lambda ep: ep.name)]

    def auth_before_request(self) -> None:
        """Before request authentication hook."""
        exceptions = []
        for auth_provider in self.auth_providers:
            try:
                user = auth_provider.before_request()
                if user is not None:
                    if login_user(user):
                        return
                    raise PermissionDenied

            except HTTPException:
                raise
            except Exception as exc:  # noqa BLE001
                log.debug(
                    "Exception encountered during before request authentication, provider: %s, exc: %s",
                    auth_provider,
                    exc,
                )
                exceptions.append(exc)
        if exceptions:
            raise AuthExceptionGroup("Exception(s) happened during the authentication process", exceptions)

    def auth_after_request(self, response: Response) -> Response:
        """After request authentication hook."""
        for auth_provider in self.auth_providers:
            result = auth_provider.after_request(response)
            if result is not None:
                return result
        return response

    @cached_property
    def _installed_packages(self) -> list[tuple[str, Version]]:
        packages: dict[str, Version] = {}
        for dist in distributions():
            name = dist.metadata.get("Name")
            version = dist.metadata.get("Version")
            if name is None or version is None:  # incomplete dist-info directory
                continue
            try:
                parsed_version = Version(version)
            except InvalidVersion:
                log.warning("skipping %s: non-PEP440 version %r", name, version)
                continue
            # distributions() is not deduplicated; keep the first on sys.path, as import resolution does
            packages.setdefault(canonicalize_name(name), parsed_version)
        return list(packages.items())

    @cached_property
    def fingerprint(self) -> dict[str, str] | None:
        """Create fingerprint of installed packages."""
        packages = self._installed_packages
        fingerprint_regex = current_app.config.get("FINGERPRINT_PACKAGES", [])
        fingerprint_regex_excludes = current_app.config.get("FINGERPRINT_EXCLUDED_PACKAGES", [])
        if not fingerprint_regex:
            log.warning("Packages fingerprinting is not configured.")
            return None
        packages = [
            pcg
            for pcg in packages
            if any(re.match(regex, pcg[0]) for regex in fingerprint_regex)
            and not any(re.match(regex, pcg[0]) for regex in fingerprint_regex_excludes)
        ]
        packages = sorted(packages, key=lambda pcg: pcg[0])

        major = ";".join([f"{pcg[0]}_{pcg[1].major}" for pcg in packages])
        minor = ";".join([f"{pcg[0]}_{pcg[1].major}_{pcg[1].minor}_{pcg[1].dev}_{pcg[1].pre}" for pcg in packages])
        patch = ";".join([f"{pcg[0]}_{pcg[1].major}_{pcg[1].minor}_{pcg[1].micro}" for pcg in packages])
        full = ";".join([f"{pcg[0]}_{pcg[1]}" for pcg in packages])

        def _str_to_fingerprint(str_: str) -> str:
            return hashlib.sha512(str_.encode("utf-8")).hexdigest()

        return {
            "major": _str_to_fingerprint(major),
            "minor": _str_to_fingerprint(minor),
            "patch": _str_to_fingerprint(patch),
            "full": _str_to_fingerprint(full),
        }

    @contextlib.contextmanager
    def login_user(self, user_email: str) -> Generator[User]:
        """Log a user in by email for the duration of the context.

        Flask-Login/Flask-Principal need an active request context to store
        the identity, so one is pushed here when called outside of a request
        (e.g. from a CLI command). The user is logged out and the pushed
        context, if any, is popped again on exit.
        """
        user = current_datastore.get_user_by_email(user_email)
        if user is None:
            raise LookupError(f"No user found with email {user_email!r}")

        ctx = None if has_request_context() else current_app.test_request_context()
        if ctx is not None:
            ctx.push()
        try:
            login_user(user)
            yield user
        finally:
            logout_user()
            if ctx is not None:
                ctx.pop()

    @cached_property
    def explainers(self) -> list[type[PermissionExplainer]]:
        """Return the list of permission explainer classes."""
        return [
            ep.load()
            for ep in sorted(
                entry_points(group="oarepo.explainers"),
                key=lambda ep: ep.name,
                reverse=True,
            )
        ]


def _is_runtime_auth_before_after_request(func: Any) -> bool:
    return (
        hasattr(func, "__qualname__")  # functools.partial issue
        and func.__qualname__ in ("OARepoRuntime.auth_after_request", "OARepoRuntime.auth_before_request")
    )


def api_finalize_app(app: Flask) -> None:
    """Finalize app.

    Args:
        app (Flask): The Flask application instance.

    """
    finalize_app(app)


def finalize_app(app: Flask) -> None:
    """Finalize app.

    Reordering of after/before requests functions are needed, because initialization is not deterministic.

    Done because we want to run this before invenio_oauth2server.ext.verify_oauth_token_and_set_current_user.

    Args:
        app (Flask): The Flask application instance.

    """
    if app.after_request_funcs.get(None):
        app.after_request_funcs[None] = sorted(
            app.after_request_funcs[None],
            key=lambda func: 0 if _is_runtime_auth_before_after_request(func) else 1,
        )
    if app.before_request_funcs.get(None):
        app.before_request_funcs[None] = sorted(
            app.before_request_funcs[None],
            key=lambda func: 0 if _is_runtime_auth_before_after_request(func) else 1,
        )

    from oarepo_runtime.fixtures import setup_fixtures

    setup_fixtures(app)

    import oarepo_runtime.indexers  # noqa imported to override the indexer
