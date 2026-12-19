"""The open-source components of the running application, from the installed metadata."""

import importlib.metadata
from email.message import Message
from pathlib import Path

import pytest

from app.adapters.installed_software import (
    frontend_components,
    homepage_of,
    installed_components,
    licence_of,
    python_components,
)
from tests.support.vendored import write_vendored


def _metadata(**fields: str | list[str]) -> Message:
    """Return core metadata with ``fields``; underscores become dashes, a list repeats a field."""
    message = Message()
    for key, value in fields.items():
        for item in value if isinstance(value, list) else [value]:
            message[key.replace("_", "-")] = item
    return message


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"License_Expression": "MIT OR Apache-2.0", "License": "BSD"}, "MIT OR Apache-2.0"),
        ({"License": "BSD-3-Clause"}, "BSD-3-Clause"),
        (
            {
                "License": "Copyright (c) someone\n\nPermission is hereby granted",
                "Classifier": [
                    "Programming Language :: Python",
                    "License :: OSI Approved :: MIT License",
                ],
            },
            "MIT License",
        ),
        (
            {"License": "x" * 65, "Classifier": ["License :: OSI Approved :: BSD License"]},
            "BSD License",
        ),
        ({"Classifier": ["License :: Public Domain"]}, "Public Domain"),
        ({"License": "UNKNOWN"}, None),
        ({"Classifier": ["License :: OSI Approved"]}, None),
        ({}, None),
    ],
)
def test_the_licence_is_the_one_the_package_declares(
    fields: dict[str, str | list[str]], expected: str | None
) -> None:
    assert licence_of(_metadata(**fields)) == expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {
                "Project_URL": [
                    "Changelog, https://example.org/changes",
                    "Source Code, https://example.org/src",
                    "Homepage, https://example.org/",
                ]
            },
            "https://example.org/",
        ),
        ({"Project_URL": ["source, https://example.org/src"]}, "https://example.org/src"),
        (
            {"Project_URL": ["Homepage, http://example.org/", "Homepage, https://example.org/"]},
            "https://example.org/",
        ),
        ({"Home_page": "https://example.org/home"}, "https://example.org/home"),
        ({"Project_URL": ["Homepage, javascript:alert(1)"]}, None),
        ({"Project_URL": ["Homepage, http://example.org/"]}, None),
        ({"Home_page": 'https://example.org/"onmouseover="x'}, None),
        ({}, None),
    ],
)
def test_only_an_https_address_is_a_homepage(
    fields: dict[str, str | list[str]], expected: str | None
) -> None:
    assert homepage_of(_metadata(**fields)) == expected


def test_python_components_are_sorted_once_by_name_without_the_application() -> None:
    found = python_components(
        [
            _metadata(Name="Jinja2", Version="3.1.6"),
            _metadata(Name="openplanner", Version="0.6.0"),
            _metadata(Name="babel", Version="2.18.0", License_Expression="BSD-3-Clause"),
            _metadata(Name="jinja2", Version="1.0"),  # shadowed, as on import
            _metadata(Name="", Version="1.0"),
            _metadata(Name="no-version"),
        ]
    )

    assert [(c.name, c.version) for c in found] == [("babel", "2.18.0"), ("Jinja2", "3.1.6")]
    assert found[0].licence == "BSD-3-Clause"


def test_a_vendored_file_is_a_component_only_while_it_ships(tmp_path: Path) -> None:
    write_vendored(
        tmp_path / "shipped", name="shipped", version="1.0.0", content=b"a", checksum_of=b"a"
    )
    write_vendored(tmp_path / "absent", name="absent", checksum_of=b"a")
    write_vendored(tmp_path / "tampered", name="tampered", content=b"a", sha256="0" * 64)

    found = frontend_components(tmp_path)

    assert [(c.name, c.version, c.licence) for c in found] == [("shipped", "1.0.0", None)]


def test_an_unreadable_manifest_lists_no_front_end_file(tmp_path: Path) -> None:
    write_vendored(tmp_path / "bad", file="../outside.js", checksum_of=b"a")

    assert frontend_components(tmp_path) == []


def test_the_installed_components_are_the_installed_distributions() -> None:
    found = {c.name.lower(): c for c in installed_components().python}

    assert found["fastapi"].version == importlib.metadata.version("fastapi")
    assert found["fastapi"].licence
    assert "openplanner" not in found
