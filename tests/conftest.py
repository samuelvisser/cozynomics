"""Shared fixtures."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.cozynomics.const import (
    DEFAULT_BOILER,
    DOMAIN,
    OPT_BOILER,
    OPT_GENERAL,
)
from custom_components.cozynomics.corrections import READINGS
from custom_components.cozynomics.migration import CONFIG_ENTRY_VERSION
from custom_components.cozynomics.overrides import OWN_COMMANDS


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture(autouse=True)
def fresh_own_commands() -> None:
    """What CozyNomics asked of devices is one per Home Assistant: start each
    test without the last test's commands."""
    OWN_COMMANDS.reset()
    READINGS.reset()


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """A current-version entry with no rooms yet."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="CozyNomics",
        version=CONFIG_ENTRY_VERSION,
        unique_id=DOMAIN,
        data={},
        options={OPT_GENERAL: {}, OPT_BOILER: dict(DEFAULT_BOILER)},
    )
