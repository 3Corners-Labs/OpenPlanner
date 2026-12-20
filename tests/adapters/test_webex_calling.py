"""Webex Calling Customer Assist as ADR 0145 step 1 built it: a descriptor, nothing live.

That it is not registered and carries no work is pinned for every such platform in
``tests/adapters/test_contact_centers.py``.
"""

from app.adapters.webex_calling import DESCRIPTOR, DESTINATION
from app.domain.contact_center import ContactCenterKind


def test_the_platform_has_its_own_kind_and_a_destination_as_its_routing() -> None:
    assert ContactCenterKind.WEBEX_CALLING_CUSTOMER_ASSIST.value == "webex_calling_customer_assist"
    assert DESCRIPTOR.kind is ContactCenterKind.WEBEX_CALLING_CUSTOMER_ASSIST
    assert DESCRIPTOR.required == {DESTINATION}
