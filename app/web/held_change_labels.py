"""The name of every heavy change that waits, for the portal, the message and the stop page.

One home (ADR 0162 step 4): a recipient reads the same words in the message, behind its link and
on *Approvals*. ``tests/web/test_held_change_labels.py`` fails for a kind without a name.
"""

from app.domain.held_changes import HeldKind

HELD_LABELS: dict[HeldKind, str] = {
    HeldKind.LOG_DESTINATION_CREATE: "approval.kind.log_destination.create",
    HeldKind.LOG_DESTINATION_UPDATE: "approval.kind.log_destination.update",
    HeldKind.LOG_DESTINATION_ENABLE: "approval.kind.log_destination.enable",
    HeldKind.LOG_DESTINATION_DISABLE: "approval.kind.log_destination.disable",
    HeldKind.LOG_DESTINATION_DELETE: "approval.kind.log_destination.delete",
    HeldKind.ALERT_TARGET_REMOVE: "approval.kind.alert_target.remove",
    HeldKind.ALERT_BOT_CHANGE: "approval.kind.alert_bot.change",
    HeldKind.PROVIDER_CREATE: "approval.kind.identity_provider.create",
    HeldKind.PROVIDER_UPDATE: "approval.kind.identity_provider.update",
    HeldKind.PROVIDER_ENABLE: "approval.kind.identity_provider.enable",
    HeldKind.PROVIDER_DELETE: "approval.kind.identity_provider.delete",
    HeldKind.LOGIN_DOMAIN_CLAIM: "approval.kind.login_domain.claim",
    HeldKind.LOGIN_DOMAIN_REMOVE: "approval.kind.login_domain.remove",
    HeldKind.LOGIN_MAPPING_CHANGE: "approval.kind.login_mapping.change",
    HeldKind.SUPERUSER_INVITE: "approval.kind.superuser.invite",
    HeldKind.SUPERUSER_GRANT: "approval.kind.superuser.grant",
    HeldKind.SUPERUSER_ENABLE: "approval.kind.superuser.enable",
    HeldKind.SUPERUSER_ADDRESS: "approval.kind.superuser.address",
    HeldKind.SUPERUSER_RESET: "approval.kind.superuser.reset",
    HeldKind.SUPERUSER_REINSTATE: "approval.kind.superuser.reinstate",
    HeldKind.SUPERUSER_ERASE: "approval.kind.superuser.erase",
    HeldKind.ORGANISATION_DELETE: "approval.kind.organisation.delete",
    HeldKind.API_ENABLE: "approval.kind.api.enable",
    HeldKind.API_CLIENT_CREATE: "approval.kind.api_client.create",
    HeldKind.API_CLIENT_UPDATE: "approval.kind.api_client.update",
    HeldKind.API_CLIENT_ROTATE: "approval.kind.api_client.rotate",
    HeldKind.API_CLIENT_ENABLE: "approval.kind.api_client.enable",
    HeldKind.CONFIGURATION_EXPORT: "approval.kind.configuration.export",
    HeldKind.CONFIGURATION_APPLY: "approval.kind.configuration.apply",
    HeldKind.MAIL_SERVER_CHANGE: "approval.kind.mail_server.change",
    HeldKind.APPROVAL_LOOSEN: "approval.kind.approval.loosen",
}
