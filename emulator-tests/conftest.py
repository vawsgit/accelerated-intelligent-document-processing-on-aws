# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The options and fixtures every theme shares: the deployed stack, and the scenario."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

FIRST_PARTY_UNDER_TEST = ("idp_common", "idp_sdk", "idp_cli")


# Fail fast if a first-party package resolves outside this checkout. These tests import
# the library as an external dependency, so nothing puts its source on `sys.path` and the
# editable-install pointer alone decides which revision runs. On a machine sharing one
# interpreter between checkouts that pointer is rewritten by whoever last ran
# `make test-cicd`, and the wrong tree produces a green run describing other code.
#
# The imports sit inside the function deliberately: this block is appended after a
# module's own imports, and module-level imports there are an E402 lint failure.
#
# Rationale, and the identity-vs-ancestry distinction:
# scripts/tests/first_party_provenance.py
def _assert_first_party_provenance(packages):
    import pathlib as _pathlib
    import sys as _sys

    for ancestor in _pathlib.Path(__file__).resolve().parents:
        gate = ancestor / "scripts" / "tests" / "first_party_provenance.py"
        if not gate.is_file():
            continue
        _sys.path.insert(0, str(gate.parent))
        try:
            from first_party_provenance import assert_resolves_in

            for package in packages:
                assert_resolves_in(package, __file__)
        finally:
            _sys.path.pop(0)
        return


_assert_first_party_provenance(FIRST_PARTY_UNDER_TEST)

from harness import browser, catalogue  # noqa: E402
from harness.deploy import deployed  # noqa: E402
from harness.scenario import Deployment, Scenario  # noqa: E402
from harness.verdict import Verdict  # noqa: E402


def _theme(item: pytest.Item) -> str:
    return item.path.parent.name


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("emulator tests")
    group.addoption("--only", help="run one theme, one scenario, or theme/scenario")
    group.addoption("--scenarios", action="store_true", help="list them and stop")
    group.addoption(
        "--keep",
        action="store_true",
        help="leave the emulator running, and reuse one deployed from the same files",
    )


def pytest_cmdline_main(config: pytest.Config) -> int | None:
    if config.getoption("--scenarios"):
        print(catalogue.text())
        return 0
    only = config.getoption("--only")
    if only and not any(
        catalogue.selected(only, theme, scenario)
        for theme, names in catalogue.scenarios().items()
        for scenario in names
    ):
        raise pytest.UsageError(
            f"no theme or scenario is named {only!r}. These are:\n{catalogue.text()}"
        )
    return None


def pytest_configure(config: pytest.Config) -> None:
    config.pluginmanager.register(Verdict(), "emulator-verdict")


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if only := config.getoption("--only"):
        items[:] = [
            item
            for item in items
            if catalogue.selected(only, _theme(item), catalogue.name(item.path))
        ]
    for item in items:
        item.add_marker(pytest.mark.emulator)
        if _theme(item) == "web_ui" and (reason := browser.unavailable()):
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(scope="session")
def deployment(request: pytest.FixtureRequest) -> Iterator[Deployment]:
    """The checkout's stack in the emulator, deployed once for the whole run."""
    web_ui = any(
        _theme(item) == "web_ui" and not item.get_closest_marker("skip")
        for item in request.session.items
    )
    keep = request.config.getoption("--keep")
    with deployed(keep=keep, web_ui=web_ui) as deployment:
        yield deployment


@pytest.fixture(autouse=True)
def only_the_emulator_is_called(deployment: Deployment) -> Iterator[None]:
    """Fail a test when anything called another host, even if a handler hid the error."""
    yield
    escaped = list(deployment.escaped)
    deployment.escaped.clear()
    assert not escaped, f"calls to hosts other than the emulator: {escaped}"


@pytest.fixture
def scenario(
    request: pytest.FixtureRequest, deployment: Deployment
) -> Iterator[Scenario]:
    """The test file's scenario, with its data folder of the same name."""
    name = catalogue.name(request.path)
    yield Scenario(name, request.path.parent / "data" / name, deployment)
    deployment.worker.wait_until_idle()
