# SPDX-FileCopyrightText: 2025 CESNET z.s.p.o
# SPDX-License-Identifier: MIT

"""Test signposting."""

from __future__ import annotations

import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest
from lxml.etree import Element
from signposting import LinkRel, Signpost

from oarepo_runtime.api import ExportEngine, ExportRepresentation
from oarepo_runtime.proxies import current_runtime
from oarepo_runtime.resources.signposting import (
    MAX_NUMBER_OF_AUTHORS,
    _media_type,
    create_linkset,
    create_linkset_json,
    export_format_signpost_links_list,
    file_content_signpost_links_list,
    landing_page_signpost_links_list,
    list_of_signpost_links_to_http_header,
    record_dict_to_json_linkset,
    record_dict_to_linkset,
    signpost_link_to_dict,
    signpost_link_to_str,
)
from oarepo_runtime.typing import record_from_result


# taken from https://github.com/inveniosoftware/invenio-records-resources/blob/master/tests/services/files/files_utils.py
def add_file_to_record(file_service, record_item_id, file_id, identity, data=None):
    """Add a file to the record."""
    file_service.init_files(identity, record_item_id, data=[{"key": file_id}])
    file_service.set_file_content(
        identity,
        record_item_id,
        file_id,
        BytesIO(data or (b"test file content: " + file_id.encode("utf-8"))),
    )
    return file_service.commit_file(identity, record_item_id, file_id)


def test_signposting_linkset(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_item = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    )
    record = record_from_result(record_item)
    file_service = current_runtime.get_file_service_for_record(record)
    file_item = add_file_to_record(file_service, record_item.id, "test.png", identity_simple)

    record_dict = service.read_draft(identity_simple, record_item.id, expand=True).to_dict()

    with (Path(__file__).parent / "data/datacite_export.json").open() as f:
        datacite_file = json.load(f)
    datacite_dict = datacite_file["data"]["attributes"]
    signposting_links = landing_page_signpost_links_list(
        datacite_dict=datacite_dict, record_dict=record_dict, short=True
    )
    signposting_linkset_json = create_linkset_json(datacite_dict=datacite_dict, record_dict=record_dict)
    signposting_linkset = create_linkset(datacite_dict=datacite_dict, record_dict=record_dict)
    signposting_linkset_without_inverse_relations = create_linkset(
        datacite_dict=datacite_dict,
        record_dict=record_dict,
        include_reverse_relations=False,
    )

    record_id = record_dict["id"]
    assert signposting_linkset_json == {
        "linkset": [
            {
                "anchor": f"https://127.0.0.1:5000/uploads/{record_id}",
                "author": [{"href": "https://orcid.org/0000-0001-5727-2427"}],
                "cite-as": [{"href": "https://doi.org/10.82433/b09z-4k37"}],
                "describedby": [
                    {
                        "href": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api",
                        "type": "application/json",
                    },
                    {
                        "href": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite",
                        "type": "application/vnd.datacite.datacite+json",
                    },
                    {
                        "href": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore",
                        "type": "application/x-dc+xml",
                    },
                ],
                "item": [
                    {
                        "href": f"https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/{file_item.file_id}",
                        "type": "image/png",
                    }
                ],
                "license": [{"href": "https://spdx.org/licenses/cc-by-4.0"}],
                "type": [
                    {"href": "https://schema.org/Dataset"},
                    {"href": "https://schema.org/AboutPage"},
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api",
                "describes": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite",
                "describes": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore",
                "describes": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/{file_item.file_id}",
                "collection": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
        ]
    }
    assert str(signposting_links) == (
        "[<Signpost rel=author target=https://orcid.org/0000-0001-5727-2427>, "
        "<Signpost rel=cite-as target=https://doi.org/10.82433/b09z-4k37>, "
        "<Signpost rel=describedby "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api "
        "type=application/json>, "
        "<Signpost rel=describedby "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite "
        "type=application/vnd.datacite.datacite+json>, "
        "<Signpost rel=describedby "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore "
        "type=application/x-dc+xml>, "
        "<Signpost rel=item "
        f"target=https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/{file_item.file_id} "
        "type=image/png>, <Signpost rel=license "
        "target=https://spdx.org/licenses/cc-by-4.0>, <Signpost rel=type "
        "target=https://schema.org/Dataset>, <Signpost rel=type "
        "target=https://schema.org/AboutPage>]"
    )
    assert signpost_link_to_str(signposting_links[0]) == "<https://orcid.org/0000-0001-5727-2427>; rel=author"

    assert signposting_linkset_without_inverse_relations == (
        f'<https://orcid.org/0000-0001-5727-2427>; rel=author; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://doi.org/10.82433/b09z-4k37>; rel=cite-as; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api>; "
        f'rel=describedby; type="application/json"; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite>; "
        'rel=describedby; type="application/vnd.datacite.datacite+json"; '
        f'anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore>; "
        'rel=describedby; type="application/x-dc+xml"; '
        f'anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/{file_item.file_id}>; "
        f'rel=item; type="image/png"; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://spdx.org/licenses/cc-by-4.0>; rel=license; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://schema.org/Dataset>; rel=type; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://schema.org/AboutPage>; rel=type; anchor="https://127.0.0.1:5000/uploads/{record_id}"'
    )
    assert signposting_linkset == (
        f'<https://orcid.org/0000-0001-5727-2427>; rel=author; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://doi.org/10.82433/b09z-4k37>; rel=cite-as; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api>; "
        f'rel=describedby; type="application/json"; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite>; "
        'rel=describedby; type="application/vnd.datacite.datacite+json"; '
        f'anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore>; "
        'rel=describedby; type="application/x-dc+xml"; '
        f'anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/{file_item.file_id}>; "
        f'rel=item; type="image/png"; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://spdx.org/licenses/cc-by-4.0>; rel=license; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://schema.org/Dataset>; rel=type; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://schema.org/AboutPage>; rel=type; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=describes; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=describes; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=describes; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=collection; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/{file_item.file_id}"'
    )

    assert record_dict_to_linkset(record_dict) == (
        f'<https://orcid.org/0000-0001-5727-2427>; rel=author; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://doi.org/10.82433/b09z-4k37>; rel=cite-as; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api>; rel=describedby; "
        f'type="application/json"; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite>; rel=describedby; "
        f'type="application/vnd.datacite.datacite+json"; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore>; rel=describedby; "
        f'type="application/x-dc+xml"; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/test.png>; rel=item; type="image/png"; '
        f'anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://spdx.org/licenses/cc-by-4.0>; rel=license; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://schema.org/Dataset>; rel=type; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://schema.org/AboutPage>; rel=type; anchor="https://127.0.0.1:5000/uploads/{record_id}", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=describes; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=describes; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=describes; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore", '
        f'<https://127.0.0.1:5000/uploads/{record_id}>; rel=collection; type="text/html"; '
        f'anchor="https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/test.png"'
    )
    assert record_dict_to_json_linkset(record_dict) == {
        "linkset": [
            {
                "anchor": f"https://127.0.0.1:5000/uploads/{record_id}",
                "author": [{"href": "https://orcid.org/0000-0001-5727-2427"}],
                "cite-as": [{"href": "https://doi.org/10.82433/b09z-4k37"}],
                "describedby": [
                    {
                        "href": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api",
                        "type": "application/json",
                    },
                    {
                        "href": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite",
                        "type": "application/vnd.datacite.datacite+json",
                    },
                    {
                        "href": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore",
                        "type": "application/x-dc+xml",
                    },
                ],
                "item": [
                    {
                        "href": f"https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/test.png",
                        "type": "image/png",
                    }
                ],
                "license": [{"href": "https://spdx.org/licenses/cc-by-4.0"}],
                "type": [
                    {"href": "https://schema.org/Dataset"},
                    {"href": "https://schema.org/AboutPage"},
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api",
                "describes": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite",
                "describes": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore",
                "describes": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
            {
                "anchor": f"https://127.0.0.1:5000/api/mocks/{record_id}/draft/files/test.png",
                "collection": [
                    {
                        "href": f"https://127.0.0.1:5000/uploads/{record_id}",
                        "type": "text/html",
                    }
                ],
            },
        ]
    }


def test_files_signposting(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_dict = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    ).to_dict()
    file_content_signposting = file_content_signpost_links_list(record_dict=record_dict)
    record_id = record_dict["id"]
    assert str(file_content_signposting) == (
        "[<Signpost rel=linkset "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id} "
        "type=application/linkset>, <Signpost rel=linkset "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id} "
        "type=application/linkset+json>, <Signpost rel=collection "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id} "
        "type=text/html>]"
    )


def test_export_format_signposting(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_dict = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    ).to_dict()
    export_format_signposting = export_format_signpost_links_list(record_dict=record_dict)
    record_id = record_dict["id"]
    assert str(export_format_signposting) == (
        f"[<Signpost rel=linkset target=https://127.0.0.1:5000/uploads/{record_id} "
        "type=application/linkset>, <Signpost rel=linkset "
        f"target=https://127.0.0.1:5000/uploads/{record_id} "
        "type=application/linkset+json>, <Signpost rel=describes "
        f"target=https://127.0.0.1:5000/uploads/{record_id} type=text/html>]"
    )


def test_landing_page_signposting(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_dict = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    ).to_dict()
    with (Path(__file__).parent / "data/datacite_export.json").open() as f:
        datacite_file = json.load(f)
    datacite_dict = datacite_file["data"]["attributes"]
    landing_page_signposting = landing_page_signpost_links_list(
        datacite_dict=datacite_dict, record_dict=record_dict, short=True
    )
    record_id = record_dict["id"]
    assert str(landing_page_signposting) == (
        "[<Signpost rel=author target=https://orcid.org/0000-0001-5727-2427>, "
        "<Signpost rel=cite-as target=https://doi.org/10.82433/b09z-4k37>, "
        "<Signpost rel=describedby "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api "
        "type=application/json>, "
        "<Signpost rel=describedby "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite "
        "type=application/vnd.datacite.datacite+json>, "
        "<Signpost rel=describedby "
        f"target=https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore "
        "type=application/x-dc+xml>, "
        "<Signpost rel=license target=https://spdx.org/licenses/cc-by-4.0>, "
        "<Signpost rel=type target=https://schema.org/Dataset>, "
        "<Signpost rel=type target=https://schema.org/AboutPage>]"
    )

    # DataCite 4.3 export has no top-level doi, the DOI is one of the identifiers
    del datacite_dict["doi"]
    url = {"identifier": "https://example.org/records/1", "identifierType": "URL"}
    for identifiers, cite_as in (
        ([url, {"identifier": "10.1234/a<1>b", "identifierType": "DOI"}], ["https://doi.org/10.1234/a%3C1%3Eb"]),
        ([{"identifier": "https://doi.org/10.1234/x", "identifierType": "doi"}], ["https://doi.org/10.1234/x"]),
        # the value must not replace the https://doi.org/ prefix
        ([{"identifier": "//example.org/x", "identifierType": "DOI"}], ["https://doi.org///example.org/x"]),
        # invalid data must not break the other links
        ([{"identifierType": "DOI"}], []),
        (None, []),
    ):
        datacite_dict["identifiers"] = identifiers
        links = landing_page_signpost_links_list(datacite_dict=datacite_dict, record_dict=record_dict, short=True)
        assert [link.target for link in links if link.rel == LinkRel.cite_as] == cite_as


def test_create_signposting_header(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_dict = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    ).to_dict()
    with (Path(__file__).parent / "data/datacite_export.json").open() as f:
        datacite_file = json.load(f)
    datacite_dict = datacite_file["data"]["attributes"]
    signposting_links = landing_page_signpost_links_list(
        datacite_dict=datacite_dict, record_dict=record_dict, short=True
    )
    signposting_header = list_of_signpost_links_to_http_header(links_list=signposting_links)
    record_id = record_dict["id"]
    assert signposting_header == (
        "Link: <https://orcid.org/0000-0001-5727-2427>; rel=author, "
        "<https://doi.org/10.82433/b09z-4k37>; rel=cite-as, "
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/mock-api>; "
        'rel=describedby; type="application/json", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/datacite>; "
        'rel=describedby; type="application/vnd.datacite.datacite+json", '
        f"<https://127.0.0.1:5000/api/test-ui-links/records/{record_id}/export/dublincore>; "
        'rel=describedby; type="application/x-dc+xml", '
        "<https://spdx.org/licenses/cc-by-4.0>; rel=license, "
        "<https://schema.org/Dataset>; rel=type, <https://schema.org/AboutPage>; "
        "rel=type"
    )


def test_model_exports(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_item = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    )

    record_dict = service.read_draft(identity_simple, record_item.id, expand=True).to_dict()

    # no mimetype or code provided
    with pytest.raises(
        ValueError,
        match="One of the parameters export_code/export_mimetype must be set, both are None",
    ):
        assert current_runtime.get_export_from_serialized_record(
            record_dict, representation=ExportRepresentation.DICTIONARY
        )

    # both mimetype and code provided
    with pytest.raises(
        ValueError,
        match="Only one of the parameters export_code/export_mimetype must be set, both are set",
    ):
        assert current_runtime.get_export_from_serialized_record(
            record_dict,
            representation=ExportRepresentation.DICTIONARY,
            export_code="a",
            export_mimetype="b",
        )

    # nonexistent export
    with pytest.raises(ValueError, match="No export found for the given mimetype or code"):
        assert current_runtime.get_export_from_serialized_record(
            record_dict,
            representation=ExportRepresentation.DICTIONARY,
            export_code="nonexistent",
        )

    export_by_code = current_runtime.get_export_from_serialized_record(
        record_dict,
        representation=ExportRepresentation.DICTIONARY,
        export_code="datacite",
    )

    assert isinstance(export_by_code, dict)

    # export as dictionary
    export_by_mimetype = current_runtime.get_export_from_serialized_record(
        record_dict,
        representation=ExportRepresentation.DICTIONARY,
        export_mimetype="application/vnd.datacite.datacite+json",
    )

    assert isinstance(export_by_mimetype, dict)

    # export as response
    export_as_response = current_runtime.get_export_from_serialized_record(
        record_dict,
        representation=ExportRepresentation.RESPONSE,
        export_mimetype="application/vnd.datacite.datacite+json",
    )

    assert isinstance(export_as_response, tuple)

    # export as xml
    export_as_xml = current_runtime.get_export_from_serialized_record(
        record_dict,
        representation=ExportRepresentation.XML,
        export_mimetype="application/x-dc+xml",
    )

    assert isinstance(export_as_xml, Element)

    # export using ExportEngine
    with ExportEngine.export_cache():
        export_as_dict_from_export_engine = ExportEngine.export(
            record_dict=record_dict, export_mimetype="application/vnd.datacite.datacite+json"
        )
        assert export_by_mimetype == export_as_dict_from_export_engine

    # export using ExportEngine with preinitialized cache
    with ExportEngine.export_cache():
        export_as_dict_from_preinitialized_export_engine = ExportEngine.export(
            record_dict=record_dict, export_mimetype="application/vnd.datacite.datacite+json"
        )
        assert export_by_mimetype == export_as_dict_from_preinitialized_export_engine
        assert export_as_dict_from_export_engine is not export_as_dict_from_preinitialized_export_engine

        export_from_cache = ExportEngine.export(
            record_dict=record_dict, export_mimetype="application/vnd.datacite.datacite+json"
        )
        assert export_by_mimetype == export_from_cache
        assert export_as_dict_from_preinitialized_export_engine is export_from_cache

    assert isinstance(export_as_xml, Element)

    model = current_runtime.models_by_schema[record_dict["$schema"]]
    model_exports = model.exports
    model._exports = []
    model._exports = model_exports


def test_signposting_with_incorrect_datacite(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_item = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    )

    record_dict = service.read_draft(identity_simple, record_item.id, expand=True).to_dict()

    signposting_linkset_json = create_linkset_json(datacite_dict=None, record_dict=record_dict)
    signposting_linkset = create_linkset(datacite_dict=None, record_dict=record_dict)

    assert signposting_linkset_json == {"linkset": []}
    assert signposting_linkset == ""


def test_signposting_max_number_of_creators(
    app_with_mock_ui_bp,
    db,
    search_with_field_mapping,
    service,
    search_clear,
    identity_simple,
    location,
):
    record_item = service.create(
        identity=identity_simple,
        data={
            "metadata": {"title": "Test Record"},
            "unknown": True,
            "files": {
                "enabled": True,
            },
        },
    )

    record_dict = service.read_draft(identity_simple, record_item.id, expand=True).to_dict()
    with (Path(__file__).parent / "data/datacite_export.json").open() as f:
        datacite_file = json.load(f)
    datacite_dict = datacite_file["data"]["attributes"]
    datacite_dict["creators"] = [deepcopy(datacite_dict["creators"][0]) for _ in range(40)]

    signposting_linkset_json = create_linkset_json(datacite_dict=datacite_dict, record_dict=record_dict)
    assert len(signposting_linkset_json["linkset"][0]["author"]) == MAX_NUMBER_OF_AUTHORS
    signposting_linkset = create_linkset(datacite_dict=datacite_dict, record_dict=record_dict)
    author_str = "rel=author"
    number_of_authors = sum(
        1
        for i in range(len(signposting_linkset) - len(author_str) + 1)
        if signposting_linkset.startswith(author_str, i)
    )
    assert number_of_authors == MAX_NUMBER_OF_AUTHORS


@pytest.mark.parametrize(
    ("mimetype", "expected"),
    [
        (
            'application/ld+json; profile="https://w3id.org/ro/crate"',
            '<https://x.org/f>; rel=item; type="application/ld+json"; profile="https://w3id.org/ro/crate"',
        ),
        ("text/plain; charset=utf-8", '<https://x.org/f>; rel=item; type="text/plain"'),
        (None, "<https://x.org/f>; rel=item"),
    ],
)
def test_media_type_with_parameters(mimetype, expected):
    # signposting rejects media type parameters, so they must be split off
    assert str(Signpost(rel=LinkRel.item, target="https://x.org/f", **_media_type(mimetype))) == f"Link: {expected}"


def test_signpost_link_to_dict_preserves_profiles():
    link = Signpost(
        rel=LinkRel.item,
        target="https://x.org/f",
        **_media_type('application/ld+json; profile="https://b.example https://a.example"'),
    )

    assert signpost_link_to_dict(link) == {
        "href": "https://x.org/f",
        "type": "application/ld+json",
        "profile": ["https://a.example", "https://b.example"],
    }
