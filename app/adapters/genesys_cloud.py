"""Genesys Cloud as a contact-center platform: its descriptor, and nothing else yet (ADR 0141).

The start of the adapter of ``ContactCenterKind.GENESYS_CLOUD`` (ADR 0032, CC-6). Step 1 of ADR
0141 builds only what the neutral model needs to hold the platform: ``DESCRIPTOR`` says which
routing a group has at Genesys Cloud (the work type and the workbin of a work item, ADR 0141
point 3) and, by declaring no interaction kind and no skills, that it carries no work yet. There
is no dispatcher, no webhook handling and no connection check, and the descriptor is deliberately
**not** in
``app.adapters.contact_centers.DESCRIPTORS``: no form offers the platform, no route answers for
it and no task is sent to it until a later step, built against a tenant, registers it.

The attribute names and their limits are a proposal that the first tenant confirms; they are the
platform's, fixed, and so constants, not settings.
"""

from app.domain.contact_center import (
    AttributeSpec,
    ContactCenterCapabilities,
    ContactCenterKind,
    ProviderDescriptor,
    TaskKind,
)

WORKTYPE = "worktype_id"
"""Routing attribute: the id of the work type a booking's work item is created with."""
WORKBIN = "workbin_id"
"""Routing attribute: the id of the workbin the work item is put in."""

ID_MAX_LENGTH = 64
"""Longest id accepted: Genesys Cloud ids are UUIDs of 36 characters; the rest is margin."""
ROUTING_VALUE_MAX_LENGTH = 255
"""Longest routing value accepted: the text of a custom attribute of the work item."""

DESCRIPTOR = ProviderDescriptor(
    kind=ContactCenterKind.GENESYS_CLOUD,
    label_key="admin.contact_center.genesys_cloud",
    attributes=(
        AttributeSpec(WORKTYPE, ID_MAX_LENGTH, True, "admin.field.genesys_worktype"),
        AttributeSpec(WORKBIN, ID_MAX_LENGTH, True, "admin.field.genesys_workbin"),
    ),
    routing_value_max_length=ROUTING_VALUE_MAX_LENGTH,
    routing_value_label_key="admin.field.genesys_routing_value",
    routing_value_hint_key="admin.field.genesys_routing_value_hint",
    capabilities=ContactCenterCapabilities(task_kinds=frozenset({TaskKind.FORM})),
)
"""What a group needs for Genesys Cloud (ADR 0141 point 3). It declares the work item (the form
task kind), which a routing needs to be stored at all, and no interaction kind and no skills, so a
flow on it is not ready and no task is built for it (ADR 0121 step 6)."""
