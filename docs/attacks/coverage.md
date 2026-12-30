# Attacks: what we count on, and what covers which list

Generated from `register.toml` by `python -m scripts.attacks doc` (ADR 0163). Do not
edit by hand. *Held by* names tests that fail when the measure goes; that shows the
measure is there, not that nobody can get past it. *Tried* is an attempt by hand.

## The attacks (25)

| Attack | Who | How | What stops it | How it is seen | Held by | Tried |
|---|---|---|---|---|---|---|
| **Look for a way in** (`scan`) | Somebody with only an address | Automatic scanning of addresses, versions and known faults, now also written and adapted by AI within hours of a disclosure | Few public addresses, no version or debug page, security headers, daily check of the images against known faults | Findings of the proxy's firewall are counted per caller and raise one alert | `tests/test_production_flags.py`<br>`tests/domain/test_waf_burst.py`<br>`tests/scripts/test_vulnerability_watch.py`<br>`tests/api/test_health.py` | never |
| **Run own code on the server** (`exploit-dependency`) | Somebody with only an address | A known fault in a library, the proxy or the base image that is not updated yet | Pinned versions with weekly and immediate security updates, image without root and with a read-only file system | The daily vulnerability watch ranks a finding by known abuse | `tests/scripts/test_vulnerability_watch.py`<br>`tests/scripts/test_check_pins.py` | never |
| **Make the application run or show what an attacker typed** (`injection`) | Somebody with only an address | Special text in a form field, a header, an upload or an address | Queries through one layer with parameters, escaped templates, strict content rules, closed lists of placeholders, a guard on exported files | Findings of the proxy's firewall are counted per caller and raise one alert | `tests/domain/test_unsafe_link_schemes.py`<br>`tests/domain/test_audit_export.py`<br>`tests/domain/test_message_texts.py`<br>`tests/api/test_parameter_pollution.py` | never |
| **See or change somebody else's booking** (`guess-link`) | Somebody with only an address | Guessing or trying many management links | Links hold a long random secret, only a fingerprint is stored, unknown links are limited per caller | Unknown links are security events with a pseudonym of the caller | `tests/domain/test_tokens.py`<br>`tests/api/test_unknown_link_limit.py`<br>`tests/api/test_security_events.py` | never |
| **Reach the booking or slot of another** (`other-booking`) | Somebody with a booking | Changing numbers or names in a request of their own booking | The link decides which booking is meant, a new time must belong to the same service | A page asked for without the link it belongs to is a security event | `tests/api/test_booking_pages.py`<br>`tests/api/test_token_confusion.py`<br>`tests/domain/test_services.py` | never |
| **Leave no time for real participants** (`fill-calendar`) | An automated visitor | Booking every free time, slowly and from many addresses, or holding times for resale | Limits per caller, a hidden field for simple bots, capacity decided inside one locked transaction | Far more bookings than usual raises an alert, and new bookings can be cancelled together | `tests/domain/test_booking_wave.py`<br>`tests/api/test_widget_api.py` | never |
| **Make the service unreachable** (`overload`) | An automated visitor | Many or heavy requests until the server or the database stops | Limits per caller and per client, body and time limits at the proxy, a watch on disk space. A flood of network traffic is for the host | The storage watch and the worker's heartbeat raise alerts; an outside uptime check sees the rest | `tests/api/test_agent_api_call_limit.py`<br>`tests/domain/test_storage.py`<br>`tests/api/test_fault_injection_booking.py` | never |
| **Collect names, hours or staffing** (`scrape`) | An automated visitor | Reading every page and answer automatically | Public pages hold no names of participants or staff and no numbers of bookings; reads are limited | Limits that are hit are security events | `tests/api/test_widget_api.py`<br>`tests/api/test_security_events.py` | never |
| **Send messages in our name to others** (`use-our-mail`) | An automated visitor | Booking with somebody else's address, or putting text of their own in a message | Messages have a fixed layout, participants cannot add text to them, bookings are limited per caller | A wave of bookings raises an alert | `tests/domain/test_message_texts.py`<br>`tests/domain/test_booking_wave.py` | never |
| **Work as a member of staff** (`steal-login`) | Somebody with only an address | Bought or guessed passwords, a stolen session cookie, tiring somebody with approval requests | Login only at the identity provider, sessions expire and can be ended, a recent login for changes and a real one for heavy changes. The second factor is a setting of the provider | Logins and refusals are in the audit log; sessions are listed per person | `tests/domain/test_admin_sessions.py`<br>`tests/admin/test_heavy_changes.py`<br>`tests/adapters/test_oidc.py`<br>`tests/admin/test_authorization_matrix.py` | never |
| **Make staff do it themselves** (`fool-staff`) | Somebody with only an address | A false mail, call or cloned voice that asks for access or an urgent change | Rights per role, a recent login for changes, a message to others when a protection is reduced, and a second person or a waiting time for heavy changes when the installation chose that. The rest is training | A change of rights or protection is in the audit log | `tests/domain/test_alert_delivery.py`<br>`tests/domain/test_custom_roles.py` | never |
| **Change bookings through a connection** (`forged-delivery`) | Somebody with only an address | A false, old or repeated message in the name of the video or contact-center platform | Every delivery is verified and may be used once within a short time | A refusal is recorded with its reason and raises an alert when it goes on | `tests/api/test_webhook_gate.py`<br>`tests/api/test_webhooks.py` | never |
| **Use the server to reach the internal network** (`reach-inside`) | A dissatisfied administrator, or their stolen session | Entering an internal address as the address of a connection | Addresses of connections are checked at every use; a log destination may be on the own network on purpose, and only a superuser sets one | A refused address shows as a connection that does not work, which raises an alert | `tests/adapters/test_guarded_transport.py` | never |
| **Look up people without a reason** (`look-around`) | A dissatisfied member of staff, or their stolen session | Opening contact details of many participants, one by one | Overviews hold no contact details, each look is on request and recorded | Many looks within an hour raise an alert to others, and can end the session | `tests/domain/test_activity_alert.py`<br>`tests/domain/test_participant_contact.py`<br>`tests/admin/test_privacy_sweep.py` | never |
| **Take data along to a next job** (`take-data-out`) | A dissatisfied member of staff, or their stolen session | Exports, reports and downloads | Exports hold no participant data, and personal data is deleted within a day after the appointment, apart from the holds that docs/dataflow.md names | Every export is in the audit log | `tests/admin/test_privacy_sweep_exports.py`<br>`tests/domain/test_audit_export.py`<br>`tests/domain/test_retention_sweep.py` | never |
| **Read or change another organisation** (`other-organisation`) | A dissatisfied member of staff, or their stolen session | Asking for objects of another organisation by address or number | One table of rights decides every request, and a second lock in the database layer refuses the row | A refusal by the second lock raises an alert to the platform | `tests/admin/test_authorization_matrix.py`<br>`tests/admin/test_tenant_isolation_concurrent.py`<br>`tests/test_isolation_sweeps.py` | never |
| **Get a higher role** (`more-rights`) | A dissatisfied member of staff, or their stolen session | Asking for pages above their role, or widening a role of their own | Rights come from one table, own roles stay within fixed bounds, roles come from the identity provider | Every refusal and every change of a role is in the audit log | `tests/admin/test_authorization_matrix.py`<br>`tests/domain/test_custom_roles.py`<br>`tests/domain/test_login_service.py` | never |
| **Keep access after leaving** (`stay-behind`) | A dissatisfied administrator, or their stolen session | A second account, client or login rule made beforehand | Accounts live at the identity provider, clients of the machine API can be withdrawn, sessions have an end | New clients, roles and login rules are in the audit log; a login rule is checked again and again | `tests/domain/test_admin_sessions.py`<br>`tests/domain/test_api_access.py`<br>`tests/domain/test_login_domain_watch.py` | never |
| **Act without anybody noticing** (`remove-witness`) | A dissatisfied administrator, or their stolen session | First switching off the log, an alert address, the bot or the mail server, also through a configuration document | Never silent: one rule for the screens and the document. It waits for a second person, or for a period in which a recipient can stop it, when the installation chose that | The other targets of the same organisation or platform get the alert, whatever level they take, and who may stop getting alerts gets a last message by the old route; the portal warns while fewer than two recipients confirmed that the alerts arrive | `tests/domain/test_alert_delivery.py`<br>`tests/domain/test_alert_farewell.py`<br>`tests/domain/test_alert_recipients.py`<br>`tests/admin/test_approvals.py`<br>`tests/domain/test_log_destination_service.py`<br>`tests/adapters/db/test_configuration_witness.py` | 2026-12-28, fixed |
| **Do damage on the way out** (`destroy`) | A dissatisfied administrator, or their stolen session | Deleting or closing services, cancelling bookings, changing settings | Deleting asks for the name typed back and is refused while something depends on it; a recent login for changes; a backup outside the reach of the portal is for the host | Every change is in the audit log; many changes by one planner raise an alert | `tests/domain/test_organisations.py`<br>`tests/domain/test_closure_service.py`<br>`tests/domain/test_activity_alert.py` | never |
| **Read passwords and keys of connections** (`secrets`) | A dissatisfied administrator, or their stolen session | The portal, a log, an error page or a copy of the database | Secrets are stored encrypted, are never shown again on a screen and masked in the log; an export carries them under a passphrase, or readable only where the host allows it | A change of a secret is in the audit log | `tests/adapters/test_secret_fields_are_sealed.py`<br>`tests/adapters/test_crypto.py`<br>`tests/test_logging.py` | never |
| **Get own code into every installation** (`poison-build`) | Somebody in the supply chain or the build | A taken-over library, build step or update | Versions pinned by content, few and checked libraries, signed images, the updater refuses what is not signed | Pull requests show every changed version; the bill of materials is scanned | `tests/scripts/test_check_pins.py`<br>`tests/scripts/test_updater.py` | never |
| **Let a coding agent do the work of the attacker** (`mislead-agent`) | Somebody in the supply chain or the build | Instructions hidden in an issue, a file, a page, or the answer of a tool or another agent | The working agreements treat such text as data, a decision waits for a person, code of a fork waits for one too, an agent has the rights of its session only | Every change is a pull request with its checks | `tests/scripts/test_decision_gate.py` | never |
| **Profit from a fault in the application** (`fail-open`) | Somebody with only an address | Causing an error in the hope that a check is skipped or an error page tells too much | On an error the answer is no; error pages hold a code and no detail | System failures raise alerts | `tests/admin/test_fault_injection_login.py`<br>`tests/api/test_fault_injection_booking.py`<br>`tests/api/test_health.py` | never |
| **Harm a participant without breaking in** (`privacy-by-design`) | A dissatisfied member of staff, or their stolen session | Joining separate facts, keeping them too long, or using them for something else | Few questions, a fixed list of personal data, deletion within a day apart from named holds, clear words before booking, the participant can cancel and correct | A sweep every night looks for data that should be gone and raises an alert | `tests/domain/test_privacy.py`<br>`tests/domain/test_purge_invariant.py`<br>`tests/domain/test_retention_sweep.py`<br>`tests/api/test_correct_details.py` | never |

## MITRE ATT&CK Enterprise, tactics (20.2)

Why: what an intruder wants at each stage, inside and outside the application. Last read on 2026-12-28.

| Item | Covered by |
|---|---|
| TA0043 Reconnaissance | `scan`, `scrape` |
| TA0042 Resource Development | `scan`, `fool-staff` |
| TA0001 Initial Access | `exploit-dependency`, `steal-login`, `fool-staff`, `poison-build` |
| TA0002 Execution | `exploit-dependency`, `injection`, `poison-build` |
| TA0003 Persistence | `steal-login`, `stay-behind` |
| TA0004 Privilege Escalation | `more-rights` |
| TA0005 Stealth | `remove-witness` |
| TA0112 Defense Impairment | `remove-witness` |
| TA0006 Credential Access | `guess-link`, `steal-login`, `secrets` |
| TA0007 Discovery | `scan`, `reach-inside` |
| TA0008 Lateral Movement | `reach-inside`, `other-organisation` |
| TA0009 Collection | `look-around`, `take-data-out` |
| TA0011 Command and Control | Does not apply: Where a server that was broken into may connect to is decided by the network of the host, outside this product |
| TA0010 Exfiltration | `look-around`, `take-data-out` |
| TA0040 Impact | `fill-calendar`, `overload`, `destroy` |

## OWASP Top 10 (2025)

Why: the faults most web applications have. Last read on 2026-12-28.

| Item | Covered by |
|---|---|
| A01 Broken Access Control | `other-booking`, `other-organisation`, `more-rights` |
| A02 Security Misconfiguration | `scan`, `secrets`, `fail-open` |
| A03 Software Supply Chain Failures | `exploit-dependency`, `poison-build` |
| A04 Cryptographic Failures | `guess-link`, `secrets` |
| A05 Injection | `injection` |
| A06 Insecure Design | `fill-calendar`, `destroy` |
| A07 Authentication Failures | `steal-login`, `forged-delivery`, `stay-behind` |
| A08 Software or Data Integrity Failures | `forged-delivery`, `poison-build` |
| A09 Security Logging and Alerting Failures | `remove-witness` |
| A10 Mishandling of Exceptional Conditions | `overload`, `fail-open` |

## OWASP API Security Top 10 (2023)

Why: the faults of machine interfaces. Last read on 2026-12-28.

| Item | Covered by |
|---|---|
| API1 Broken Object Level Authorization | `other-booking`, `other-organisation` |
| API2 Broken Authentication | `guess-link`, `steal-login` |
| API3 Broken Object Property Level Authorization | `other-booking`, `more-rights` |
| API4 Unrestricted Resource Consumption | `overload` |
| API5 Broken Function Level Authorization | `other-organisation`, `more-rights` |
| API6 Unrestricted Access to Sensitive Business Flows | `fill-calendar`, `use-our-mail` |
| API7 Server Side Request Forgery | `reach-inside` |
| API8 Security Misconfiguration | `scan` |
| API9 Improper Inventory Management | `scan` |
| API10 Unsafe Consumption of APIs | `forged-delivery` |

## OWASP Automated Threats (read 2026-12-28)

Why: what bots do with functions that work as designed, such as booking. Last read on 2026-12-28.

| Item | Covered by |
|---|---|
| OAT-001 Carding | Does not apply: There are no payments, cards or balances |
| OAT-002 Token Cracking | `guess-link` |
| OAT-003 Ad Fraud | Does not apply: There are no advertisements |
| OAT-004 Fingerprinting | `scan` |
| OAT-005 Scalping | `fill-calendar` |
| OAT-006 Expediting | `fill-calendar` |
| OAT-007 Credential Cracking | `steal-login` |
| OAT-008 Credential Stuffing | `steal-login` |
| OAT-009 CAPTCHA Defeat | Does not apply: There is no captcha to defeat (ADR 0160) |
| OAT-010 Card Cracking | Does not apply: There are no payments, cards or balances |
| OAT-011 Scraping | `scrape` |
| OAT-012 Cashing Out | Does not apply: There are no payments, cards or balances |
| OAT-013 Sniping | `fill-calendar` |
| OAT-014 Vulnerability Scanning | `scan` |
| OAT-015 Denial of Service | `overload` |
| OAT-016 Skewing | `fill-calendar` |
| OAT-017 Spamming | `use-our-mail` |
| OAT-018 Footprinting | `scan` |
| OAT-019 Account Creation | Does not apply: Participants have no accounts; staff accounts live at the identity provider |
| OAT-020 Account Aggregation | Does not apply: There are no participant accounts to gather |
| OAT-021 Denial of Inventory | `fill-calendar` |

## OWASP Top 10 for Agentic Applications (2026)

Why: attacks on the AI agents that help to build this product, and on bots that use the machine API. Last read on 2026-12-28.

| Item | Covered by |
|---|---|
| ASI01 Agent Goal Hijack | `mislead-agent` |
| ASI02 Tool Misuse and Exploitation | `mislead-agent` |
| ASI03 Identity and Privilege Abuse | `stay-behind`, `mislead-agent` |
| ASI04 Agentic Supply Chain Vulnerabilities | `poison-build` |
| ASI05 Unexpected Code Execution | `mislead-agent` |
| ASI06 Memory and Context Poisoning | `mislead-agent` |
| ASI07 Insecure Inter-Agent Communication | `mislead-agent` |
| ASI08 Cascading Failures | `mislead-agent` |
| ASI09 Human-Agent Trust Exploitation | `fool-staff` |
| ASI10 Rogue Agents | `mislead-agent` |

## LINDDUN privacy threat types (read 2026-12-28)

Why: harm to participants, also without a break-in. Last read on 2026-12-28.

| Item | Covered by |
|---|---|
| L Linking | `scrape`, `privacy-by-design` |
| I Identifying | `scrape`, `look-around`, `privacy-by-design` |
| Nr Non-repudiation | `privacy-by-design` |
| D Detecting | `scrape`, `privacy-by-design` |
| Dd Data Disclosure | `guess-link`, `look-around`, `take-data-out` |
| U Unawareness and Unintervenability | `privacy-by-design` |
| Nc Non-compliance | `privacy-by-design` |
