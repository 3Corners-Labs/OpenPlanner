# Handover: groepsagenda met Webex Contact Center

Datum: 22 oktober 2026
Status: ontwerp vastgesteld; de bouw loopt. Per besluit staat in `docs/adr-status.md` wat gebouwd is (gecontroleerd tegen de code op 30 oktober 2026)
Doel van dit document: alles wat een ontwikkelaar (of Claude Code) nodig heeft om zonder deze gespreksgeschiedenis te starten.
Terminologie: dit document spreekt van "deelnemer"; in de software heet die persoon sinds ADR 0077 "deelnemer" (Engels: participant). De tekst hieronder blijft ongewijzigd.

---

## 1. Wat we bouwen, in één alinea

Een lichtgewicht boekingsdienst waarmee deelnemers op een eigen pagina per groep (bijvoorbeeld `afspraak.organisatie.nl/g/balie-2025`), waarnaar de website van de opdrachtgever linkt na zijn eigen keuzeboom, een tijdslot kiezen bij een *groep* (een skill/wachtrij in Webex Contact Center). Dezelfde pagina kan als widget in een bestaande website worden ingebed. De groep heeft eigen openingstijden, slotlengte en per tijdvak een capaciteit n (aantal beschikbare medewerkers). De deelnemer krijgt een bevestiging per mail met .ics, de deelnemerslink naar een Webex-videogesprek, en links om te wijzigen of te annuleren. Vijf minuten voor de start maakt de dienst via Webex Connect een taak aan in de wachtrij van de groep, met de hostlink; de eerste vrije medewerker pakt hem op. Na afloop worden alle persoonsgegevens verwijderd. Beheerders beheren groepen op basis van hun rol uit de IdP.

## 2. Beslissingen die vaststaan

| # | Beslissing | Reden |
|---|---|---|
| B1 | Eigen bouw, geen Tymeslot/Cal.diy-aanpassing | Organisatiemodel en branding per organisatie ontbreken in beide; de agendaconflict-engine (hun kern) hebben wij niet nodig. Tymeslot (AGPL) dient als referentieontwerp, niet als codebron. |
| B2 | Python 3.12, FastAPI, SQLAlchemy 2, Alembic. Database: SQLite (WAL) op één VM; Postgres alleen als er ooit een tweede VM komt. Keuze is een configuratieregel. | Zo licht mogelijk; 80 boekingen/dag rechtvaardigt geen aparte databaseserver. JSON en DuckDB afgewezen (geen gelijktijdige schrijvers/transacties). |
| B3 | Jobs in een eigen tabel (`jobs`: type, run_at, booking_id, pinned_start, status, attempts), worker-lus pollt elke 30 s met `BEGIN IMMEDIATE` | Werkt op SQLite én Postgres; jobs overleven herstart; annuleerbaar per boeking. Geen Redis, geen Celery. |
| B4 | Beheer-UI server-rendered (Jinja2 + HTMX), widget als Web Component in vanilla JS | Geen frontend-framework te onderhouden. |
| B5 | Medewerker wordt nooit vastgelegd bij boeking | Capaciteit is een teller; toewijzing doet de WxCC-wachtrij op het startmoment. |
| B6 | Webex Connect is de enige brug naar WxCC én doet sms | Zit in het WxCC-abonnement; één leverancier minder. |
| B7 | Videolink via Webex Instant Connect (voorkeur) of Webex Meetings API (fallback) | Instant Connect: host-/gastlink zonder persoonlijke licentie. Zie open punt O1. |
| B8 | Drie rollen uit IdP-claims; geen eigen gebruikerstabel voor beheerders | Superuser, organisatiebeheerder, groepsbeheerder. |
| B9 | PII-verwijdering als job, uiterlijk 24 uur na einde slot, inclusief back-upbeleid | Zie §7. |
| B10 | Code, commits, repo-docs in het Engels; gebruikersinterface NL + EN (uitbreidbaar) | Tooling en toekomstige bijdragers. Vertaalbestanden via Babel/gettext. |
| B11 | Geen captcha (ook geen Google reCAPTCHA of Cloudflare Turnstile); rate limiting + honeypot + een melding bij veel meer boekingen dan gebruikelijk (ADR 0160) | Geen call naar derde land vanaf een organisatiepagina; een captcha houdt een bot met een echte browser niet tegen en deelnemers met een beperking wel. |
| B12 | NL Design System componenten voor widget en beheer-UI | Toegankelijkheidsverantwoording grotendeels overgenomen. |
| B13 | Widget in shadow DOM met design-tokens: leest `--booking-*` CSS-variabelen van de gastpagina, erft lettertype, stelt onderdelen bloot via `::part()`; NLDS-tokens als standaard | Widget volgt de branding van de website waarop hij staat, zonder dat de CSS van die website de widget kan breken. Mails gebruiken de organisatiebranding uit het beheer. |
| B14 | Standaard: standalone pagina per groep op eigen (sub)domein in de huisstijl van de organisatie; embed is optie. Geen routeringsstap in deze dienst: de keuzeboom is van de opdrachtgever, wij zijn het eindstation per URL. | Referentie: afspraken.voorbeeld.nl (keuzeboom) → videobellen.voorbeeld.nl/{slug} (agenda, 24sessions; product wordt beëindigd). Geen CSP/CORS-afstemming nodig in de standaardvariant. |
| B15 | Formulier vraagt alleen e-mail, naam, telefoon (telefoon optioneel per groep). Geen SSN, geen national eID. Aangevuld door ADR 0055: voornaam en achternaam apart, en per groep eigen velden met vaste controles en een markering voor persoonsgegevens. | Minimale PII; bevestigd door het referentievoorbeeld. |
| B16 | Veiligheid wordt geborgd door een niet te omzeilen CI-pijplijn, verplichte menselijke review per PR met vaste checklist, en externe toetsing (pentest, toegankelijkheidsonderzoek). Claude Code merget alleen op expliciete instructie van de product owner, bij groene CI (ADR 0012). | Gegenereerde code is vlot en ziet er goed uit; het risico is dat niemand hem leest. Zie §12. |

## 3. Domeinmodel

```
Organisation      (id, name, branding: logo, accent, sender_name, sender_email, locale_default)
Group             (id, organisation_id, name, slug, wxcc_queue_id, slot_minutes, video_provider,
                   email_intro_nl/en, email_outro_nl/en, sms_enabled, timezone)
ScheduleRule      (id, group_id, weekday, opens, closes, capacity, valid_from, valid_to)
ScheduleOverride  (id, group_id, date, opens, closes, capacity | closed=true)   # ziekte, afwijkende uren
HolidayCalendar   (id, slug, name) + Holiday (calendar_id, date, name)   # superuser, herbruikbaar
                   organisatie kiest kalenders; groep erft, kiest zelf of houdt een feestdag open (ADR 0025)
GroupPage         (group_id, title_nl/en, intro_nl/en, duration_label, phone_required: bool)
Slot              (id, group_id, start, end, capacity_snapshot)   # ontstaat bij eerste boeking
Booking           (id, slot_id, status[confirmed|cancelled|completed|no_show],
                   name, email, phone, note, locale, management_token_hash,
                   guest_join_url, host_join_url, video_room_id,
                   wxcc_task_id, created_at, cancelled_at, pii_purged_at)
Job               (id, type, run_at, booking_id, pinned_start, status, attempts, last_error)
                   types: send_confirmation, send_reminder_email, send_reminder_sms,
                   create_video_room, dispatch_wxcc_task, purge_pii
AuditEvent        (id, actor, action, entity, at)   # zonder PII
```

Regels:
- `Slot` wordt aangemaakt bij de eerste boeking in een transactie (`BEGIN IMMEDIATE` op SQLite, `SELECT ... FOR UPDATE` op Postgres) op `(group_id, start)`; capaciteit wordt op dat moment vastgepind uit `ScheduleRule`/`ScheduleOverride`. Partiële unieke index op `(group_id, start) WHERE status='live'` als backstop. (Patroon overgenomen van Tymeslot `GroupScheduling`.)
- Vol = aantal niet-geannuleerde boekingen ≥ `capacity_snapshot`. Vol slot wordt niet getoond.
- Wijzigen = nieuwe boeking in nieuw slot + oude op `cancelled`, in één transactie; videoroom en jobs worden opnieuw gemaakt.
- Elke tijdgebonden job pint `slot.start`; bij uitvoeren controleert hij of de boeking nog `confirmed` is en of de starttijd onveranderd is, anders stopt hij stil. (Patroon van Tymeslot reminder-jobs.) Bij annuleren/wijzigen worden openstaande jobs van de boeking verwijderd.
- `management_token` wordt één keer getoond in de mail-URL en alleen gehasht opgeslagen.
- Groep, onderwerp, skill, wachtrij (ADR 0081): een `Group` is tegelijk de agenda waarin een deelnemer boekt, het team dat het gesprek voert en de standaardwachtrij. Wat de deelnemer kiest is een **onderwerp** (een vaste lijst per groep met een vaste code, `groups.routing`); wat een medewerker heeft is een **skill** (blijft in het contactcenter); waar het werk heen gaat is een **wachtrij**. Een groep kan ook routingvragen uit een vaste catalogus aanzetten (`preferred_language`, `channel_preference`). Onderwerp en antwoorden staan als codes op de boeking (`subject_code`, `routing_answers`), zijn geen persoonsgegevens, en gaan alleen als gekoppelde routingvariabelen mee in de taak naar het contactcenter. Een blok kan aangeven welke onderwerpen het aanbiedt (`ScheduleRule.subjects`).

## 4. Externe koppelingen

| Koppeling | Richting | Wat | Status |
|---|---|---|---|
| Webex Instant Connect URL API | uit | per boeking 1 host- en 1 gastlink | O1: tokentype en vervaltijd verifiëren |
| Webex Meetings API (fallback) | uit | create/update/delete meeting op service-account; Join a Meeting voor start-/joinLink | gedocumenteerd |
| Webex Connect inbound webhook | uit | op T-5: `{booking_id, first_name, host_join_url, queue_id, locale}` | Connect-flow: Create Task → Queue Task (dynamische queue) |
| Webex Connect SMS | uit | herinnering en bevestiging per sms | Connect-flow met SMS-node |
| SMTP / EU-mailprovider | uit | bevestiging, herinnering, annulering, wijziging | per organisatie afzender |
| IdP (OIDC) | in | login beheer; claims: `role`, `org`, `groups[]` | O3: claimnamen afspreken |
| Bestaande website | in | standaard: link naar `/g/{slug}`; optioneel widget via `<script src>` + `<openplanner-booking group="...">` | Bij embed: CSP en CORS vastleggen |

## 5. Flows

**Boeken.** Widget → `GET /api/v1/groups/{slug}/availability?from&to` → `POST /api/v1/bookings` (rate-limited, honeypot) → transactie slot+booking → jobs: `create_video_room` (direct), `send_confirmation` (na videoroom), `send_reminder_email` (T-24h), `send_reminder_sms` (T-2h, optioneel), `dispatch_wxcc_task` (T-5m), `purge_pii` (slot.end + 24h).

**T-5 naar WxCC.** `dispatch_wxcc_task` → check boeking nog geldig → POST naar Connect-webhook → sla `wxcc_task_id` op uit antwoord → bij fout: retry met backoff (3x) en daarna alert naar beheer.

**Wijzigen/annuleren.** `GET /b/{token}` → toont boeking → `POST /b/{token}/cancel` of `/reschedule` → jobs opnieuw → mail.

**Noodsluiting (ADR 0024, besluit product owner 2026-10-25).** Beheer sluit een groep (of alle groepen van een organisatie) per direct of vanaf een moment, met of zonder einde, met een toelichting in NL en EN → geen boekingen of direct bellen in die periode, melding op `/g/{slug}` → bevestigde afspraken in de periode worden `suspended` (niet verwijderd): herinneringen en WxCC-taak vervallen, deelnemer krijgt mail met toelichting en link om zelf een nieuwe tijd te kiezen of te annuleren → beheer kan updates mailen, afspraken verzetten, weer bevestigen of annuleren (ook in bulk) → gegevens van nog opgeschorte afspraken worden uiterlijk 30 dagen na het einde van de sluiting gepurged (afwijking op §7, bevestigen in DPIA).

**Niet opgepakt na X minuten (open punt O2).** Voorstel: Connect meldt via webhook `task.abandoned` terug; dienst stuurt sms/mail "we bellen u terug" en zet status `no_show_agent`. X per groep instelbaar, standaard 10 minuten.

## 6. Rollen en beheer

| Rol | Mag |
|---|---|
| superuser | alles: organisaties, IdP-config, SMTP, Connect-credentials, branding, alle boekingen inzien |
| org_admin | eigen organisatie: groepen, regels, overrides, routering, mailteksten, boekingen van eigen groepen |
| group_admin | eigen groepen: regels, overrides, mailteksten, boekingen inzien |

Autorisatie: één `require_scope(org_id, group_id)`-dependency in FastAPI; elke query op groepsdata filtert op de scope uit het token. Geen uitzonderingen in de code; test met negatieve cases.

Beheerscherm: eigen ingang (`/admin`), OIDC-login, server-rendered. Agenda-inzage per groep per dag/week; boekingen zonder PII na purge.

## 7. Privacy en retentie

- Bewaartermijn PII: tot uiterlijk `slot.end + 24h`; een organisatie kan een kortere termijn kiezen (`personal_data_retention_hours`, 1 tot 24 uur, ADR 0149). Job `purge_pii` verwijdert `first_name, last_name, email, phone, form_answers, guest_join_url, host_join_url, trial_join_url`, de koppelingen met de videovergadering en de WxCC-taak (`video_room_id, trial_room_id, wxcc_task_id`) en de providertekst in de gebeurtenissen, vervangt de hash van de beheerlink door een willekeurige waarde en zet `pii_purged_at`. Het woord is "verwijderd", nooit "geanonimiseerd": de rij blijft staan voor statistiek (groep, slot, status) en kan samen met andere gegevens nog naar een persoon wijzen (ADR 0102).
- Geannuleerde boekingen: purge binnen dezelfde termijn na annulering. Een geschorste boeking (sluiting) wordt uiterlijk verwijderd op het vroegste van: einde van de sluiting + 30 dagen, of `closure_max_retention_days` na het einde van het oorspronkelijke slot.
- Logs: nooit PII; structlog met een processor die bekende velden maskeert; test die dit afdwingt.
- Back-ups (ADR 0102, twee soorten met elk een eigen doel; ze worden niet door elkaar gehaald):
  - **Terugdraaikopie bij een update (rollback, gebouwd).** De updater maakt vóór elke update een kopie in `data/backups` (modus 600, map 700). De kopie leeft 24 uur (`BACKUP_LIFETIME`, vast: het is het herstelvenster van een update, geen bewaarbeleid) en wordt verwijderd door de updater en, als tweede vangnet, door de worker, ook zonder updater of timer. De applicatie versleutelt de kopie niet: het volume moet versleuteld zijn, dat is een eis aan de host (de go-live-checklist vraagt erom). Systeemstatus toont de leeftijd van de oudste kopie en waarschuwt als die ouder is dan 24 uur plus een korte respijtperiode.
  - **Disaster recovery (niet gebouwd; verantwoordelijkheid van de hostingpartij, open punt O7).** Geen instelling van de applicatie. Het contract met de host moet vastleggen: *versleuteld* (opgeslagen en onderweg); *termijn* (een vaste maximale leeftijd, passend bij de DPIA; richtwaarde: de PII-termijn plus 7 dagen); *toegang* (alleen benoemde rollen, met een log van wie een kopie las of terugzette); *vernietiging* (kopieën worden aan het einde van de termijn vernietigd, met een bewijs daarvan); *herstelproef* (één per jaar, met datum en uitkomst). De opdrachtgever kan hiervan bewijs opvragen.
  - **Herstelprocedure** (staat in `docs/runbook.md`, in deze volgorde): `maintenance on` → kopie terugzetten → `purge-overdue` → retentieoverzicht toont 0 boekingen met gegevens voorbij hun moment → `sessions end-all --reason restore` → `maintenance off`. De stap `purge-overdue` is nodig omdat een kopie ouder is dan de levende gegevens en dus persoonsgegevens kan bevatten die op het levende systeem al verwijderd waren.
- Leveranciers: mail, sms (Connect), WxCC-taakcontext: retentie contractueel vastleggen; in WxCC alleen voornaam + URL meegeven.
- DPIA en verwerkersovereenkomsten: eigenaar is de opdrachtgever; deze dienst levert het gegevensstroomdiagram.

## 8. Niet-functioneel

- Volume: ~80 boekingen/werkdag, piek 20/min. Eén VM, 2 containers (web, worker) met SQLite volstaat.
- Beschikbaarheid: 99,5% kantoortijd; buiten kantoortijd mag de widget "gesloten" tonen.
- Toegankelijkheid: WCAG 2.2 AA (Besluit digitale toegankelijkheid, EN 301 549). axe-core in CI vangt ~40%; daarnaast verplicht: toetsenbordbediening van het kalendergrid, focusbeheer per stap, `aria-live` voor statuswijzigingen, geen tijdslimiet (2.2.1), geen puzzel-captcha (3.3.8), geen dubbele invoer (3.3.7), doelgrootte 24 px (2.5.8), `prefers-reduced-motion`. Handmatige test met NVDA (Windows) en VoiceOver (macOS/iOS), gebruikerstest met mensen met een beperking, en een gepubliceerde toegankelijkheidsverklaring vóór livegang. Het videogesprek zelf: zie O8.
- Beveiliging: zie CLAUDE.md §Security. Externe pentest vóór livegang (verplicht stellen in contract).
- Hosting: EU, bij voorkeur bestaande hosting of NL-provider. Geen calls naar derde landen vanuit de widget.
- Taal: NL en EN in widget en mails; code Engels.

## 9. Repo-structuur

```
booking/
  app/
    domain/        # entities, services, policies (geen framework-imports)
    adapters/      # webex_instant_connect.py, webex_meetings.py, webex_connect.py, mail.py, sms.py, idp.py
    api/           # FastAPI routers v1 (public) en admin
    admin/         # Jinja2 templates, HTMX views
    jobs/          # Procrastinate tasks
    i18n/          # gettext .po/.mo
  widget/          # Web Component, esbuild → dist/booking-widget.js
  migrations/      # Alembic
  tests/           # unit (domain), integration (db), contract (adapters met recorded fixtures), e2e (playwright)
  docs/            # ADRs, runbook, dataflow, DPIA-input
  CLAUDE.md  README.md  CONTRIBUTING.md  SECURITY.md  CHANGELOG.md
  docker-compose.yml  Dockerfile  .github/workflows/
```

## 10. Werkpakketten (volgorde)

1. Skelet: repo, CI, docker-compose (web + worker, SQLite-volume), Alembic, structlog, healthchecks, CLAUDE.md. *(2 dagen)*
2. Domein: groepen, regels, overrides, slotberekening, boeken met lock, wijzigen, annuleren; 90% unit-coverage op domain. *(5 dagen)*
3. Public API + widget: availability, booking, beheerlinks; NLDS-componenten; i18n NL/EN; axe-tests. *(5 dagen)*
4. Mail + .ics + jobs: bevestiging, herinnering, annulering, wijziging; Procrastinate; pinning-logica. *(3 dagen)*
5. Webex-adapter: Instant Connect (of Meetings API na O1); contract-tests met opgenomen antwoorden. *(2 dagen)*
6. Webex Connect: webhook T-5, retry, sms-herinnering; Connect-flow bouwen en documenteren. *(3 dagen)*
7. Beheer-UI + OIDC + rollen; agenda-inzage; groepspagina-teksten en branding per organisatie. *(5 dagen)*
8. PII-purge, back-upbeleid, audit-events, logmaskering + tests. *(2 dagen)*
9. Hardening: volledige pijplijn uit §12 groen, ZAP-scan, mutation-score ≥ 90% per kritieke module, pentest-voorbereiding, runbook, DPIA-input. *(3 dagen)*

Totaal ca. 30 werkdagen voor één ontwikkelaar, plus reviewtijd van een tweede persoon (reken 15%). Reken 20% extra voor afstemming met contactcenterbeheer en de websitebeheerder.

## 11. Open punten (beslissen vóór WP5/6/7)

| # | Vraag | Eigenaar |
|---|---|---|
| O1 | Instant Connect: productie-token (Service App?) en vervaltijd van links. Als links < 4 weken geldig zijn → Meetings API. | technisch |
| O2 | Wat gebeurt er als de taak na X minuten niet is opgepakt? Terugbellen, herplannen, melding? | contactcenterbeheer |
| O3 | OIDC-claims voor rol/organisatie/groepen; wie beheert groepslidmaatschap in de IdP? Stand 5 november 2026 (productowner): standaard de meegeleverde Keycloak, waarin de organisatie medewerkers en rollen zelf beheert; daarna elke OIDC-provider per organisatie via routering op het domeinsuffix (ADR 0083, 0106). Claimnamen zijn alleen nodig voor een eigen provider. | identity-beheer |
| O4 | Zit een medewerker in meer dan één groep (skill)? Zo ja, capaciteit per groep lager dan echte bezetting. | contactcenterbeheer |
| O5 | Branding: huisstijl-eisen per organisatie; is één logo per organisatie genoeg? Deels beantwoord: het productlogo (het open-slot-beeldmerk in de beheer-UI, de favicon en de voettekst "Afspraken via OpenPlanner") is vastgelegd in ADR 0060 (aangenomen 2026-10-30, deels gebouwd: beeldmerk, favicon en voettekst staan er; de optionele beweging LG-4 niet) en staat los van de organisatiebranding van ADR 0041. Open blijft de huisstijl per organisatie. | communicatie |
| O6 | WxCC-licentie: digitale kanalen en Connect inbegrepen? | contracten |
| O7 | Hosting en back-upbeleid; wie is verwerkingsverantwoordelijke voor de DPIA? Stand 5 november 2026 (productowner): bij zelf hosten liggen hosting, back-up en herstel bij het platformteam van de afnemer, en is de afnemer verwerkingsverantwoordelijke. 3Corners heeft dan geen toegang tot gegevens. | privacy officer |
| O8 | Toegankelijkheid van het videogesprek: Nederlandse live-ondertiteling in Webex beschikbaar? Tolk NGT als derde deelnemer (extra gastlink) en een vinkje daarvoor op het formulier? | dienstverlening + contactcenterbeheer |
| O9 | "Nu direct een gesprek starten" naast inplannen (zoals 24sessions bood): technisch een directe taak in de wachtrij zonder slot, maar vraagt realtime zicht op bezetting en wachttijd uit WxCC. Fase 2 of helemaal niet? | dienstverlening |
| O10 | Wie is de menselijke reviewer per PR (§12), en wie voert de externe pentest en het toegankelijkheidsonderzoek uit? Zonder antwoord geen livegang. Stand 5 november 2026 (productowner): de afnemer regelt de pentest en het toegankelijkheidsonderzoek. Open blijft de menselijke reviewer per PR; bouwwerk merget nu op groen (ADR 0078). | opdrachtgever |
| O11 | Idee, niet voor nu: een API op de planning waarmee de WxCC AI Agent (chat en spraak) afspraken kan opvragen, boeken, verzetten en annuleren. Bot, spraakherkenning en tekst-naar-spraak doet Webex CC; wij leveren alleen de API. De deelnemer identificeert zich met het telefoonnummer uit de boeking en bevestigt via een code of link per e-mail/sms, die doorverwijst naar de bestaande beheerpagina. Zo hoeft er geen PII naar het AI-platform. Open: service-authenticatie van de bot, rate limiting op telefoonnummer (raden), en of WxCC AI Agent-acties en de licentie (O6) dit toelaten. Stap 1 is gebouwd (ADR 0023): API-clients met OAuth client credentials, rechten per client, vrije tijden opvragen en een superuser-scherm met noodstop; de API staat standaard uit. Stap 2 (wijzigen via bevestiging door de deelnemer) volgt. | dienstverlening + technisch |
| O12 | Idee, niet voor nu: beschikbaarheid per medewerker uit de eigen agenda (Exchange, Google, HCL Notes) via free/busy, zodat een afspraak een vaste medewerker krijgt en die bij wijzigen behouden blijft. Raakt B1 en B5, vraagt rechten op agenda's van medewerkers en een aanvulling op de DPIA. Tot dan blijft bezetting een aantal per tijdblok (ADR 0027) en verdeelt de wachtrij (WxCC of de eigen wachtrij van ADR 0043). | dienstverlening + technisch |
| O13 | Nieuw onderwerp: een live overzicht van widgets in de beheer-UI (meldingen, eigen wachtrij, boekingen van vandaag als aantallen, recente wijzigingen, lopende taken, systeemstatus, eigen rol), elk met een eigen recht uit de matrix, zonder persoonsgegevens, werkend zonder JavaScript en met een klein eigen script voor verversen (patroon ADR 0048). Aangenomen in ADR 0061 (2026-10-30) en deels gebouwd: zes widgets (eigen rol, boekingen van vandaag, recente wijzigingen, wachtrij, lopende taken, systeemstatus) en de grafieken staan er; nog niet het live verversen, de meldingen en pop-ups, de wachttijddrempels en het filter op organisatie en groep. De regel dat overzichten en lijsten nooit persoonsgegevens tonen is aangenomen en gebouwd (ADR 0063). Te beslissen: de wachttijddrempels per organisatie (klasse D) en de pollinterval (klasse C) staan in ADR 0061; wat er per ADR gebouwd is staat in `docs/adr-status.md`. | dienstverlening + contactcenterbeheer |
| O14 | Nieuw onderwerp: een persoonlijke indeling van dat overzicht per beheerder (kolommen, volgorde, grootte, weergave), bewaard op het medewerkerrecord van ADR 0046, met per organisatie vergrendelde widgets. Voorgesteld in ADR 0062 (2026-10-30), niet gebouwd; het personeelsrecord van ADR 0046 bestaat (stap 1), maar de rest van ADR 0046 (stap 2 en 3) is nog niet gebouwd. Te beslissen: aannemen van ADR 0062 zodra ADR 0046 gebouwd is. | dienstverlening + technisch |
| O15 | Nieuw onderwerp: contactcenterplatforms naast Webex Contact Center. Genesys Engage via GMS nu en Genesys Cloud CX later, beide te ondersteunen (antwoord productowner 5 november 2026). Vraagt het aannemen en bouwen van ADR 0032 en per variant een ADR voor de adapter: API, authenticatie en de terugmelding van taken. | productowner + contactcenterbeheer |
| O16 | Nieuw onderwerp: rapportage over afspraken. Een rapportagescherm in het portaal en een export als CSV, zonder persoonsgegevens, naast de events in de SIEM of BI-omgeving van de afnemer (antwoord productowner 5 november 2026). Te beslissen: inhoud, rechten en de plek in de beheerstructuur (ADR 0047). | dienstverlening + productowner |
| O17 | Nieuw onderwerp: meer berichtkanalen. E-mail, sms, RCS, WhatsApp, Signal en iMessage, naar keuze van de deelnemer (één of meer). Elk kanaal wordt gevalideerd zoals de e-mail, en een plaats komt vrij als de deelnemer niet binnen een termijn reageert (uitbreiding van ADR 0009 en 0056). Na te gaan per kanaal: een officiële zakelijke API, de aanbieder en de verwerkersbeoordeling. De termijn wordt een instelling per organisatie (klasse D, ADR 0042), zoals bij ADR 0056. | productowner + privacyofficer |
| O18 | Nieuw onderwerp: sms via een open standaard naast Webex Connect. SMPP is het protocol dat de meeste sms-aggregators aanbieden. Te beslissen in een ADR: sessiebeheer, TLS, een afhankelijkheid of eigen protocolcode, en de verbinding per organisatie als kanaalinstelling met een verzegeld secret (ADR 0008, 0022). | technisch |

## 12. Borging van kwaliteit en veiligheid bij AI-ondersteund bouwen

Uitgangspunt: "onkraakbaar" bestaat niet. Wat wel kan: bekende fouten uitsluiten, het aanvalsoppervlak klein houden, en elke release aantoonbaar door dezelfde controles laten gaan. Het grootste risico bij gegenereerde code is niet de code zelf, maar dat niemand hem leest.

### Zes lagen
1. **Ontwerp**: threat model (STRIDE per flow) en abuse-cases per endpoint (slot vollopen door bot, token raden, verplaatsen naar slot van andere groep, PII via foutmelding). Abuse-cases worden tests.
2. **Bouw**: domein zonder framework, één autorisatiepunt, geen raw SQL, geen PII in logs; laagscheiding afgedwongen met `import-linter`.
3. **CI**: elke PR, blokkerend, niet te omzeilen (branch protection, geen `[skip ci]`, geen force-push naar main).
4. **Review**: elk PR door een mens met de checklist hieronder. Claude Code opent PR's, merget nooit.
5. **Extern**: pentest vóór livegang en jaarlijks; toegankelijkheidsonderzoek; `SECURITY.md` en `/.well-known/security.txt` voor responsible disclosure.
6. **Run**: automatische dependency-updates, dagelijkse image-scan, alerting op 401/403-pieken en op purge-achterstand.

### Pijplijn

Per PR (blokkerend):
| Controle | Tool |
|---|---|
| Lint, format | `ruff` |
| Types | `mypy --strict` |
| Laagscheiding | `import-linter` |
| Tests + coverage (domain ≥ 90%, totaal ≥ 75%), autorisatiematrix (rol × endpoint × eigen/andere groep), abuse-cases | `pytest`, `pytest-cov` |
| Statische security | `bandit`, `semgrep` (p/python, p/owasp-top-ten, p/secrets, eigen regels: geen `print`, geen PII-velden in logregels) |
| Dependencies | `pip-audit`, `uv lock --check`, `pip-licenses` tegen toegestane lijst |
| Secrets | `gitleaks` |
| Container | `hadolint`, `trivy` (CVE + misconfig), non-root, read-only fs |
| API-fuzzing | `schemathesis` tegen de OpenAPI-spec |
| Toegankelijkheid en UX | Playwright keyboard-only flow, `axe-core` nul schendingen, Lighthouse a11y ≥ 95 |
| Migraties | Alembic up én down op verse database |
| SBOM | CycloneDX + `grype` |

Bij merge naar main (extra):
| Controle | Tool |
|---|---|
| Dynamische scan | OWASP ZAP baseline tegen gestarte container |
| Testkwaliteit | `mutmut` op de kritieke modules van `app/domain/` (elk ≥ 90%, ADR 0152); vangt tests die alleen het happy path raken |
| Supply chain | image signen met `cosign`; deploy accepteert alleen gesigneerde images |

Periodiek:
| Controle | Frequentie |
|---|---|
| Renovate/Dependabot, security-updates direct | wekelijks |
| `trivy` op draaiende image, ZAP full scan tegen staging | wekelijks |
| Controle `purge_pii`-achterstand = 0 | dagelijks, met alert |
| Externe pentest | vóór livegang, daarna jaarlijks en na grote wijziging |

### Reviewchecklist (mens, elk PR)
1. Welk endpoint of welke job is nieuw of gewijzigd, en staat `require_scope` erop?
2. Welke invoer komt van buiten, en waar wordt die gevalideerd?
3. Kan hier PII in een log, foutmelding, URL of externe payload komen?
4. Welke test zou falen als deze wijziging een fout bevatte?
5. Is er een dependency bij, en waarom?

### Wat buiten de code georganiseerd moet worden
- Een reviewer die Python leest en de vijf vragen kan beantwoorden.
- Extern pentestbureau met het threat model als input.
- Toegankelijkheidsonderzoek met NVDA/VoiceOver en gebruikers met een beperking.
- Privacy officer voor DPIA en verwerkersovereenkomsten (Webex, mail, hosting).
- Eigenaar van productiesecrets en rotatiebeleid.

### Aanbevolen: repo-skill `security-review`
Een skill in `.claude/skills/security-review/` die bij elk PR de vijf reviewvragen beantwoordt en de abuse-cases naloopt vóór de mens kijkt. Maakt de machinereview consistent en de mensenreview korter.

## 13. Referentiemateriaal uit Tymeslot (ontwerp, geen code overnemen)

- `lib/tymeslot/meetings/group_scheduling.ex` — slot-lock en capaciteitssnapshot
- `lib/tymeslot/notifications/scheduling_rules.ex`, `emails/email_scheduler/meeting_scheduler.ex` — reminder-jobs met gepinde starttijd en unieke sleutels
- `lib/tymeslot/meetings/participant_schema.ex` — management-token gehasht
- `lib/tymeslot/workers/webhook_worker.ex`, `webhooks/payload_builder.ex` — HMAC-handtekening, delivery-id, backoff
- `lib/tymeslot/integrations/video/providers/provider_behaviour.ex` — provider-interface met rolgebonden join-URL

Bronnen: Webex Instant Connect Meeting Links (developer.webex.com/docs/instant-connect-meeting-links), Webex Connect WxCC task nodes (help.webexconnect.io), Webex Meetings API Join a Meeting.
