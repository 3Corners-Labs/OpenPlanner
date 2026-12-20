"""Genesys Cloud as ADR 0141 step 1 built it: a descriptor in the neutral model, nothing live.

That it is not registered and carries no work is pinned for every such platform in
``tests/adapters/test_contact_centers.py``.
"""

from app.adapters.genesys_cloud import DESCRIPTOR, WORKBIN, WORKTYPE
from app.domain.contact_center import ContactCenterKind


def test_the_platform_has_its_own_kind_and_descriptor() -> None:
    assert ContactCenterKind.GENESYS_CLOUD.value == "genesys_cloud"
    assert DESCRIPTOR.kind is ContactCenterKind.GENESYS_CLOUD
    assert DESCRIPTOR.required == {WORKTYPE, WORKBIN}
