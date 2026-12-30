"""Which table is configuration and which is state (ADR 0099): the rules that keep it true."""

from app.adapters.db.models import Base
from app.adapters.db.sealed import SEALED
from app.domain.configuration_tables import CONFIGURATION_TABLES, STATE_TABLES
from app.domain.privacy import PII_FIELDS


def test_every_table_of_the_model_is_configuration_or_state() -> None:
    tables = set(Base.metadata.tables)

    assert tables == CONFIGURATION_TABLES | STATE_TABLES, (
        "classify every table in app/domain/configuration_tables.py"
    )
    assert not CONFIGURATION_TABLES & STATE_TABLES


def test_every_sealed_column_of_a_configuration_table_is_in_the_sealed_list() -> None:
    sealed = {
        (table.name, column.name)
        for table in Base.metadata.sorted_tables
        if table.name in CONFIGURATION_TABLES
        for column in table.columns
        if column.name.endswith("ciphertext")
    }

    sealed.add(("held_changes", "request_ciphertext"))  # no configuration, but it is sealed
    assert sealed == {(table, cipher) for table, _, cipher, _ in SEALED}, (
        "a sealed column needs an entry in SEALED, or a rekey leaves its secret unreadable"
    )


def test_no_configuration_table_has_a_column_that_holds_personal_data() -> None:
    columns = {
        f"{table.name}.{column.name}"
        for table in Base.metadata.sorted_tables
        if table.name in CONFIGURATION_TABLES
        for column in table.columns
        if column.name in PII_FIELDS
    }

    assert columns == set(), "a personal-data column outside bookings travels in a document"
