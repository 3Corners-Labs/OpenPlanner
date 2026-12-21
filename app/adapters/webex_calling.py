"""Webex Calling Customer Assist as a contact-center platform: its descriptor, nothing else yet.

The start of the adapter of ``ContactCenterKind.WEBEX_CALLING_CUSTOMER_ASSIST`` (ADR 0032, CC-6;
ADR 0145). Step 1 of ADR 0145 builds only what the neutral model needs to hold the platform:
``DESCRIPTOR`` says which routing a group has there (the number of the Customer Assist call
queue that the participant's browser calls, ADR 0145 point 3) and, by declaring no interaction
kind and no skills, that it carries no work yet. There is no token issuer, no webhook handling
and no connection check, and the descriptor is deliberately **not** in
``app.adapters.contact_centers.DESCRIPTORS``: no form offers the platform, no route answers for it
and nothing is issued for it until a later step, built against a tenant, registers it.

``ROUTING_VALUE_MAX_LENGTH`` is a placeholder, not a fact about the platform: see its docstring.
The attribute name and its limit are a proposal that the first tenant confirms; they are the
platform's, fixed, and so constants, not settings.
"""

from app.domain.contact_center import (
    AttributeSpec,
    ContactCenterCapabilities,
    ContactCenterKind,
    ProviderDescriptor,
    TaskKind,
)

DESTINATION = "destination_number"
"""Routing attribute: the number the participant's browser calls (a Customer Assist call queue)."""

DESTINATION_MAX_LENGTH = 32
"""Longest destination accepted: an E.164 number is at most 16 characters with its plus sign; the
rest is margin for an extension."""
ROUTING_VALUE_MAX_LENGTH = 64
"""Longest routing value accepted. The platform has no use for one (a call is routed by the
destination): the neutral model asks every descriptor for a limit, and ADR 0145 step 3 decides
whether a descriptor may leave the routing value out."""

DESCRIPTOR = ProviderDescriptor(
    kind=ContactCenterKind.WEBEX_CALLING_CUSTOMER_ASSIST,
    label_key="admin.contact_center.webex_calling_customer_assist",
    attributes=(
        AttributeSpec(
            DESTINATION,
            DESTINATION_MAX_LENGTH,
            True,
            "admin.field.webex_calling_destination",
            "admin.field.webex_calling_destination_hint",
        ),
    ),
    routing_value_max_length=ROUTING_VALUE_MAX_LENGTH,
    routing_value_label_key="admin.field.webex_calling_routing_value",
    capabilities=ContactCenterCapabilities(task_kinds=frozenset({TaskKind.FORM})),
)
"""What a group needs for Webex Calling Customer Assist (ADR 0145 point 3). It declares the form
task kind, which a routing needs to be stored at all and which here stands for the call itself
(there is no work item), and no interaction kind and no skills, so a flow on it is not ready and
nothing is built for it (ADR 0121 step 6)."""
