"""The portal's label of every registered event (ADR 0103 step 5).

The register (``app.domain.log_events``) holds the English sentence that goes to a log
destination. The portal never shows that line: its screens render the action through
``app/i18n``, in the language of the person reading. An action has its label here, under
``log.event.<action>`` in both catalogues, unless an older home already names it:

    audit.event.* / audit.job.*  ``EVENT_LABELS`` of ``app/admin/audit_routes.py`` (events of
                                 before the register, kept as they are)
    a permission or API scope    ``app.web.authz_labels``

``tests/web/test_log_event_labels.py`` fails when a registered audit, system or security
action has no label in any of the three, so a new action cannot reach the audit page as a
raw code.
"""

LOG_EVENT_LABELS: dict[str, str] = {
    "tenancy.boundary": "log.event.tenancy.boundary",
    "booking.video_unavailable": "log.event.booking.video_unavailable",
    "flow.check": "log.event.flow.check",
    "proxy.line": "log.event.proxy.line",
    "proxy.security": "log.event.proxy.security",
    "proxy.waf.finding": "log.event.proxy.waf.finding",
    "waf.burst": "log.event.waf.burst",
    "alert.delivery_failed": "log.event.alert.delivery_failed",
    "alert.recipient_confirmed": "log.event.alert.recipient_confirmed",
    "webhook.subscription_gap": "log.event.webhook.subscription_gap",
    "webhook.organisation_registered": "log.event.webhook.organisation_registered",
    "webhook.previous_secrets_removed": "log.event.webhook.previous_secrets_removed",
    "webhook.previous_secrets_failed": "log.event.webhook.previous_secrets_failed",
    "webhook.refusal_alert": "log.event.webhook.refusal_alert",
    "agent_api.invalid_request": "log.event.agent_api.invalid_request",
    "agent_api.refused": "log.event.agent_api.refused",
    "idp.discovery_failed": "log.event.idp.discovery_failed",
    "idp.discovery_refused": "log.event.idp.discovery_refused",
    "oidc.discovery_failed": "log.event.oidc.discovery_failed",
    "oidc.invalid_token": "log.event.oidc.invalid_token",  # nosec B105 - a catalogue key
    "oidc.issuer_mismatch": "log.event.oidc.issuer_mismatch",
    "oidc.mfa_missing": "log.event.oidc.mfa_missing",
    "oidc.no_role": "log.event.oidc.no_role",
    "oidc.no_scope": "log.event.oidc.no_scope",
    "oidc.subject_refused": "log.event.oidc.subject_refused",
    "oidc.response_issuer_mismatch": "log.event.oidc.response_issuer_mismatch",
    "oidc.token_exchange_failed": "log.event.oidc.token_exchange_failed",
    "oidc.too_many_entitlements": "log.event.oidc.too_many_entitlements",
    "admin.login.mfa_missing": "log.event.admin.login.mfa_missing",
    "settings.secret_file_readable": "log.event.settings.secret_file_readable",
    "widget.origin_refused": "log.event.widget.origin_refused",
    "booking_rows.rollup": "log.event.booking_rows.rollup",
    "closure.retention_notice": "log.event.closure.retention_notice",
    "group.erased": "log.event.group.erased",
    "idp.created": "log.event.idp.created",
    "idp.deleted": "log.event.idp.deleted",
    "idp.disabled": "log.event.idp.disabled",
    "idp.enabled": "log.event.idp.enabled",
    "idp.updated": "log.event.idp.updated",
    "heavy_change.proposed": "log.event.heavy_change.proposed",
    "heavy_change.approved": "log.event.heavy_change.approved",
    "heavy_change.stopped": "log.event.heavy_change.stopped",
    "heavy_change.carried_out": "log.event.heavy_change.carried_out",
    "heavy_change.lapsed": "log.event.heavy_change.lapsed",
    "idp.key_rotated": "log.event.idp.key_rotated",
    "idp.test_login": "log.event.idp.test_login",
    "idp.domain_check": "log.event.idp.domain_check",
    "mail.domain_check": "log.event.mail.domain_check",
    "idp.domain_claimed": "log.event.idp.domain_claimed",
    "idp.domain_failed": "log.event.idp.domain_failed",
    "idp.domain_removed": "log.event.idp.domain_removed",
    "idp.domain_verified": "log.event.idp.domain_verified",
    "dispatch.fallback": "log.event.dispatch.fallback",
    "integration.health": "log.event.integration.health",
    "integration.webhooks_missing": "log.event.integration.webhooks_missing",
    "logging.destination": "log.event.logging.destination",
    "public_address": "log.event.public_address",
    "chat.limit_reached": "log.event.chat.limit_reached",
    "contact_center.held_twice": "log.event.contact_center.held_twice",
    "retention.sweep": "log.event.retention.sweep",
    "simulator.event": "log.event.simulator.event",
    "simulator.prepare": "log.event.simulator.prepare",
    "wallboard.session_started": "log.event.wallboard.session_started",
    "wallboard.session_refused": "log.event.wallboard.session_refused",
    "wallboard.refusal_alert": "log.event.wallboard.refusal_alert",
    "queue.not_picked_up": "log.event.queue.not_picked_up",
    "booking.details_corrected": "log.event.booking.details_corrected",
    "system.version": "log.event.system.version",
    "tls.certificate": "log.event.tls.certificate",
    "staff.suspended_inactive": "log.event.staff.suspended_inactive",
}
"""Catalogue key of the label per registered action that no older home labels."""
