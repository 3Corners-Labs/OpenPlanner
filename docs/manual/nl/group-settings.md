# Groepsinstellingen

Een groep is één team dat videogesprekken met deelnemers voert, met een eigen afsprakenpagina
op `/g/<webadres>`. Op dit scherm stelt u in hoe die afspraken eruitzien en waar ze terechtkomen.
U opent het via **Overzicht → groep → Instellingen**. Alleen een organisatiebeheerder of
superuser kan instellingen wijzigen; voor het opslaan vraagt het portaal soms opnieuw om in te
loggen.

Wijzigingen gelden voor nieuwe afspraken. Bestaande afspraken blijven zoals ze zijn geboekt.

Bovenaan staat *Op deze pagina*: een lijst met alle onderwerpen van dit scherm (algemeen, koppelingen, identiteitsprovider, boekingsformulier, controle en archiveren) waarmee u er direct naartoe springt. Archiveren ziet u alleen als u een groep mag archiveren.

## Webadres

Bij het aanmaken mag u het webadres leeg laten: het portaal maakt het dan uit de naam. Wat u
zelf invult, zet het portaal om naar de regels: kleine letters, cijfers en streepjes, zonder
accenten, hoogstens 64 tekens (`Financiën Videogroep` wordt `financien-videogroep`). Is dat adres al
in gebruik, dan ziet u het voorgestelde adres terug en kiest u een ander.

Het webadres (de *slug*) staat vast zodra de groep is aangemaakt. Websites van de organisatie
linken ernaar, dus een nieuw adres zou die links breken. Is een ander adres echt nodig, maak dan
een nieuwe groep aan.

## Planning

<!-- field: name -->
### Naam

De naam van de groep zoals deelnemers en medewerkers hem zien: op de afsprakenpagina, in
bevestigingen en herinneringen, en in de taak bij het contactcenter. Kies een naam die een
deelnemer herkent, bijvoorbeeld "Klantenservice" in plaats van een interne teamcode.

<!-- field: timezone -->
### Tijdzone

Alle tijden van deze groep (tijdblokken, tijdslots, e-mails) gelden in deze zone. Zomer- en
wintertijd gaan automatisch. Voor Nederland is dat `Europe/Amsterdam`.

<!-- field: slot_minutes -->
### Duur van een gesprek

Hoe lang één afspraak duurt, in minuten: een veelvoud van 5, van 5 tot 480. De tijdblokken van
de groep worden in stukken van deze lengte verdeeld; elk stuk is een tijdslot dat een deelnemer
kan kiezen.

Zolang er afspraken in de toekomst staan, kunt u de duur niet wijzigen. Anders zouden die
afspraken niet meer op een tijdslot passen. Wacht tot ze voorbij zijn, of verzet ze eerst.

<!-- field: min_notice_minutes -->
### Minimale aanlooptijd

Hoe lang van tevoren een tijdslot dichtgaat voor nieuwe boekingen. Bij 60 kan een deelnemer om
10:00 niet meer boeken voor 10:30, wel voor 11:00.

Deze waarde moet minstens zo groot zijn als **Doorzetten naar de wachtrij**. Een afspraak moet
geboekt zijn voordat hij naar het contactcenter gaat.

<!-- field: horizon_days -->
### Vooruit boeken

Hoeveel dagen vooruit deelnemers kunnen kiezen, van 1 tot 366. Houd dit in lijn met hoe ver het
rooster van het team vaststaat: een tijdslot dat te boeken is, moet ook bemand zijn.

<!-- field: max_bookings_per_email -->
### Afspraken per e-mailadres

Hoeveel toekomstige afspraken één e-mailadres tegelijk bij dit team mag hebben, van 1 tot 10.
Standaard 3. Mensen boeken vaak voor een ander, bijvoorbeeld een ouder voor een kind of een
mantelzorger voor een naaste; zet het getal daarom niet te laag. Een afspraak die is geannuleerd
of voorbij is, telt niet mee. Hetzelfde e-mailadres twee keer op hetzelfde moment kan nooit:
dat is bijna altijd een dubbele klik. Bij een weigering toont de pagina hetzelfde scherm
"controleer uw e-mail" als bij elke afspraak; alleen de e-mail aan dat adres legt uit waarom de
afspraak niet kon. Een geweigerde poging staat niet in de agenda.

<!-- field: reschedule_auto_send -->
### Voorstellen automatisch versturen

Standaard uit. Zijn er te weinig medewerkers voor de afspraken in een tijdslot, dan kan de
assistent zelf nieuwe tijden voorstellen aan de laatst gemaakte afspraken, zonder dat een planner
die eerst bekijkt. Zet dit alleen aan voor een team dat daarmee akkoord is. De deelnemer
bevestigt altijd zelf, kiest een andere tijd of annuleert: zonder de deelnemer verschuift niets.
Elk automatisch voorstel staat in het auditlog, met het systeem als uitvoerder.

<!-- field: reschedule_auto_delay_minutes -->
### Wachttijd voor automatische voorstellen

Hoe lang een tekort precies hetzelfde moet blijven voordat de voorstellen worden verstuurd, van 5
tot 120 minuten. Standaard 15. Zo kunt u een typefout in de bezetting nog herstellen: verandert
het tekort of verdwijnt het, dan begint het wachten opnieuw.

<!-- field: reschedule_auto_max_bookings -->
### Hoogste aantal afspraken voor automatisch versturen

Van 1 tot 100, standaard 10. Zijn er meer afspraken betrokken, dan verstuurt de assistent niets en
vraagt hij een planner de voorstellen op de agenda te bekijken; de planners krijgen daar één keer
bericht van. Zo verplaatst een fout in de bezetting niet een hele dag.

<!-- field: dispatch_kind -->
### Hoe afspraken bij medewerkers komen

- **Contactcenter**: kort voor de start (zie **Doorzetten naar de wachtrij**) komt de afspraak
  als taak in de wachtrij van het team in het contactcenter. De eerste vrije medewerker pakt hem
  op. Dit is de standaard.
- **Eigen wachtrij van OpenPlanner**: voor teams zonder contactcenter. Medewerkers loggen in op
  OpenPlanner en pakken een wachtende afspraak op. De deelnemer krijgt altijd de eerste vrije
  medewerker. Er gaat geen taak naar het contactcenter, ook niet als de velden hieronder zijn
  ingevuld.

Een wijziging geldt voor afspraken die nog niet zijn doorgezet. Een afspraak die al als taak in
het contactcenter staat, blijft daar. Lukt het contactcenter niet (storing van Webex Connect of
Webex Contact Center), dan kunt u de groep tijdelijk op de eigen wachtrij zetten.

Terug naar **Contactcenter** kiezen kan alleen als de organisatie een contactcenter heeft om naartoe
te sturen: een eigen koppeling onder **Kanalen** van de organisatie, of de koppeling van de
installatie. Anders weigert OpenPlanner de keuze en blijft de groep op de eigen wachtrij. Een groep
die al op **Contactcenter** staat, blijft gewoon te wijzigen. Een configuratiepakket dat een groep
naar **Contactcenter** terugzet, wordt in de portal en de API op dezelfde manier geweigerd; het
hostcommando kent die controle niet.

<!-- field: dispatch_fallback -->
### Terugval als het contactcenter uitvalt

Alleen voor een groep met **Contactcenter**. Met **Eigen wachtrij** komt een afspraak in de
wachtrij van OpenPlanner, gemarkeerd **Terugval**, als:

- het doorzetten van die afspraak definitief mislukt (na de herhaalde pogingen), of
- het contactcenter van de organisatie onbereikbaar is (zie *Gezondheid* op Koppelingen): de hele
  groep valt dan terug. Een melding gaat naar de beheerders, de wachtrij toont een banner, en in
  de agenda staat bij elke afspraak **Terugval**.

Is het contactcenter weer in orde, dan eindigt de terugval vanzelf en gaan afspraken die nog niet
zijn opgepakt alsnog naar het contactcenter. Wie de afspraken van de groep beheert, kan de
terugval ook zelf beëindigen in de wachtrij. De deelnemer merkt niets: de link, de wachtkamer en
de regels voor annuleren en verplaatsen blijven gelijk.

Kies dit alleen als het team de wachtrij kent en kan werken. Wat het team ziet en hoe het
eindigt, staat in [Contactcenter inrichten](contact-center-setup.md), stap 10.

<!-- field: fallback_space_room_id -->
### Webex-ruimte van het team (terugval)

Optioneel. Het id van de Webex-ruimte van het team. Bij terugval plaatst de bot van de organisatie
(zie *Meldingen aan beheerders* op Koppelingen van de organisatie) daar een bericht, en per afspraak die in de wachtrij
komt de begintijd, de voornaam en een link naar de wachtrij. Nooit de link naar het gesprek: die
krijgt alleen wie de afspraak oppakt. Die berichten blijven in Webex staan nadat OpenPlanner de
gegevens van de afspraak heeft verwijderd; zie [Contactcenter inrichten](contact-center-setup.md),
stap 10 en 11.

<!-- field: participant_change_lead_minutes -->
### Verplaatsen door de deelnemer tot (minuten vooraf)

Tot hoeveel minuten voor de start de deelnemer de afspraak kan verplaatsen, standaard 60. Het
getal is nooit kleiner dan **Doorzetten naar de wachtrij** en hoogstens 1440 (een dag).
Annuleren kan altijd tot het gesprek begint; dat is vast en niet instelbaar. Het geldt voor
contactcenter en eigen wachtrij. Een afspraak die later wordt geboekt dan dit getal, kan de
deelnemer alleen nog annuleren.

<!-- field: queue_visible_from_minutes -->
### Zichtbaar in de wachtrij (minuten vooraf, eigen wachtrij)

Alleen bij de eigen wachtrij. Hoeveel minuten voor de start een afspraak in de wachtrij van de
medewerkers verschijnt, van 0 tot 120. Standaard 15. Een afspraak blijft zichtbaar tot het
einde.

<!-- field: queue_free_pick_allowed -->
### Medewerkers mogen zelf een afspraak kiezen (eigen wachtrij)

Alleen bij de eigen wachtrij. **Nee** (standaard): medewerkers pakken altijd de volgende
afspraak op, zodat elke deelnemer de eerste vrije medewerker krijgt. **Ja**: ze kunnen ook een
andere afspraak uit de lijst oppakken. Dat is een werkafspraak binnen het team, geen
beveiliging.

<!-- field: calendar_invite_address -->
### Agenda-uitnodiging naar (eigen wachtrij)

Alleen bij de eigen wachtrij, en optioneel. Een gedeelde mailbox of verzendlijst van het team,
zoals `team-balie@example.org`. Per afspraak krijgt dat adres een agenda-uitnodiging met
de tijd, de voornaam van de deelnemer, het afspraaknummer en een link naar de wachtrij. Wordt
de afspraak verzet, geannuleerd of opgeschort, dan wordt de uitnodiging ingetrokken.

De link naar het gesprek staat er bewust niet in: die krijgt een medewerker pas als hij de
afspraak oppakt. De uitnodiging staat in de mailbox van het team en valt buiten de
bewaartermijn van OpenPlanner. Controleer het adres daarom goed; het staat ook op de
overzichtspagina van de groep en in het auditlog.

<!-- field: dispatch_lead_minutes -->
### Doorzetten naar de wachtrij

Hoeveel minuten voor de start de afspraak als taak naar Webex Contact Center gaat, van 0 tot 60.
De deelnemer kan de afspraak daarna nog annuleren via de link in de bevestiging; verplaatsen kan
tot **Verplaatsen door de deelnemer tot**.

Kies dit ruim genoeg dat een medewerker de taak kan oppakken voordat de deelnemer in het
videogesprek wacht, bijvoorbeeld 5 minuten.

<!-- field: planner_change_min_lead_minutes -->
### Wijzigen door een planner

Tot hoeveel minuten voor de start een planner een afspraak vanuit de [agenda](group-agenda.md)
mag verplaatsen of annuleren, standaard 60. Daarna krijgt de deelnemer geen bericht meer op tijd:
bel de deelnemer dan. Het getal is nooit kleiner dan **Doorzetten naar de wachtrij** en hoogstens
1440 (een dag).

<!-- field: phone_mode -->
### Telefoonnummer op het formulier

Of het boekingsformulier om een telefoonnummer vraagt:

| Keuze | Betekenis |
|---|---|
| Niet gevraagd | Het formulier heeft geen telefoonveld. |
| Optioneel | De deelnemer mag een nummer opgeven, bijvoorbeeld voor een sms-herinnering. |
| Verplicht | Zonder nummer kan de deelnemer niet boeken. |

Vraag alleen om een nummer als het team het echt gebruikt. Het nummer wordt, net als naam en
e-mailadres, 24 uur na de afspraak gewist.

## Onderwerpen en routing

Laat deelnemers een onderwerp kiezen, vraag een voorkeurstaal of manier van contact, en geef die
keuzes als codes door aan het contactcenter. Dat stelt u in op een eigen scherm: zie
[Onderwerpen en routing](group-routing.md).

## Koppelingen: video en contactcenter

Laat deze velden leeg zolang de koppeling niet is ingericht. Afspraken werken dan gewoon, maar
zonder videogesprek of taak bij het contactcenter. De gegevens om in te vullen krijgt u van de
beheerder van Webex en Webex Contact Center. De hele inrichting, stap voor stap, staat in
[Contactcenter inrichten](contact-center-setup.md).

<!-- field: video_host_email -->
### Webex-host

Het e-mailadres van een Webex-account met licentie. Op dit account worden de videogesprekken
ingepland. Medewerkers die inloggen met een account van de organisatie worden automatisch
cohost, zodat ze het gesprek kunnen leiden zonder dat de host aanwezig is.

Gebruik een functioneel account (bijvoorbeeld `videogesprekken@acme.nl`), geen
persoonlijk account: het moet blijven werken als een medewerker vertrekt.

Zodra u een nieuw adres opslaat, controleert OpenPlanner de koppeling meteen, net als de knop
**Koppeling controleren** onderaan de pagina: er wordt een proefmeeting ingepland en weer
verwijderd, en voor een groep met een contactcenterkoppeling gaat er een proef-work item door
de flow (zie *WxCC business address*). De uitslag staat na het opslaan onder **Koppeling
controleren**. Daarna controleert het platform elke groep met een host of een
contactcenterkoppeling vanzelf, standaard eens per dag. Gaat er
iets mis (geen licentie, verkeerd account, ontbrekende rechten), dan staat dat als
systeemmelding *Koppeling gecontroleerd* in het logboek van de groep, met het antwoord van
Webex eronder; die melding herhaalt zich tot het is opgelost en meldt één keer dat het weer
goed is. Zo hoort u het voordat een deelnemer een afspraak zonder videogesprek krijgt.

De controle kijkt ook naar de **achtergrondtaken (worker)**: het onderdeel van OpenPlanner dat
de videomeetings echt aanmaakt. De proefmeeting draait in de beheeromgeving, de afspraken in de
worker. De controle meldt of de worker draait en welke versie, of hij dezelfde versie draait
als de beheeromgeving (anders is een update half doorgevoerd), of hij met de Webex- en de
WxCC-instellingen is gestart, en hoeveel taken van deze groep mislukt zijn of te lang wachten. Een taak wacht te
lang als hij langer dan de platforminstelling *Taak achterstallig na* (standaard 10 minuten)
over zijn tijd is.

<!-- field: wxcc_business_address -->
### WxCC business address

**Koppeling controleren** stuurt met deze velden een **proef-work item** door Webex Contact
Center, precies zoals een afspraak dat doet: met soort `probe`, een referentie die bij geen
afspraak hoort en de voornaam "Probe", dus zonder gegevens van een deelnemer. Het wacht dan tot
WxCC het aanmaken en het beëindigen terugmeldt (standaard 60 seconden). Zo weet u dat token,
rechten, asset, abonnement en webhook in één keer werken. OpenPlanner beëindigt het item zelf. De
flow hoort een tak voor soort `probe` te hebben die het item weghoudt bij de medewerkers; ontbreekt
die, dan ziet u een waarschuwing. Blijft een melding uit, dan noemt de uitslag wat er mist
(abonnement of webhook).

Het adres van het *digital channel asset* in Webex Contact Center waarop taken van deze groep
binnenkomen. Meerdere groepen kunnen hetzelfde adres gebruiken; de routeringswaarde bepaalt dan
de wachtrij. Hoe u de asset inricht: [Contactcenter inrichten](contact-center-setup.md), stap 3.

<!-- field: wxcc_control_hub -->
### Waar het staat in Control Hub

De controle gebruikt de namen van OpenPlanner; hier staat elk onderdeel in Control Hub
(admin.webex.com > **Contact Center**). Flows wijzigt u in **Flow Designer**, dat vanuit de flow
opent. Control Hub is Engelstalig; de namen staan hier zoals daar.

| In de controle | In Control Hub | Waar u op let |
|---|---|---|
| Regio | de URL van Contact Center, of **Settings** > *Data location* | moet gelijk zijn aan de regio van OpenPlanner |
| Work item-kanaal | **Digital settings** > **Custom Channels** | *Channel type* Work item; de naam is het *WxCC work item-kanaal* van de groep |
| Asset, business address | **Digital settings** > **Assets** | *Channel*, *Business address* (het *WxCC business address* van de groep) en **Data schema** |
| Entry point | **Customer experience** > **Channels** | het kanaal van type Work item dat naar de asset wijst; *Status* actief, een *Routing flow* gekozen |
| Flow | **Customer experience** > **Flows** > de routing flow | *Flow variables*, **Case**, **Queue Contact**, **Screen Pop**, **End Flow**; publiceer na een wijziging |
| Wachtrij | **Customer experience** > **Queues** | *Channel type* Work item, en de **Multimedia profiles** van agents (*User management*) staan work items toe |
| Service App, scopes | developer.webex.com > *My Webex Apps*; goedgekeurd in Control Hub > **Apps** > **Service Apps** | scopes `cjp:config_read`, `cjp:config_write`, `cjp:user` |
| Abonnement | niet in Control Hub; alleen via de API | `register-webhooks` op de server maakt het aan |

<!-- field: wxcc_asset_schema -->
### Dataschema van de WxCC-asset

Webex Contact Center neemt een work item van OpenPlanner alleen aan als het *Data schema* van de
asset precies deze velden heeft. Meldt **Koppeling controleren** dat het work item geweigerd
wordt, vraag de beheerder van het contactcenter dan de asset in Control Hub aan te passen:
**Contact Center** > **Digital settings** > **Assets** > de asset met het business address
van deze groep > **Data schema**. Wijzig een veld met het potlood en voeg een ontbrekend veld
toe met **Add a field**.

| Field key | Display name (vrij) | Viewable | Required |
|---|---|---|---|
| `bookingReference` | Afspraak | Yes | **Yes** |
| `firstName` | Voornaam | Yes | No |
| `startTime` | Starttijd | Yes | No |
| `groupName` | Team | Yes | No |
| `meetingLink` | Videogesprek | **No** | No |
| `kind` | Soort | Yes | No |

`meetingLink` is **niet zichtbaar** (Viewable: No). De agent desktop toont een zichtbaar
`meetingLink` als een eigen link die in het tabblad van de desktop opent, en die haalt de agent
uit de desktop (de browser vraagt *Site verlaten?*). De agent opent het gesprek daarom via de
**Screen Pop** van de flow, in een nieuw browsertabblad. De waarde blijft in het work
item: de Screen Pop leest hem daar. **Risico:** zonder Screen Pop heeft de agent dan helemaal
geen link naar het gesprek. Controleer op een testtenant dat de Screen Pop de link toont,
voordat je het veld in productie verbergt.

Typ de field keys precies zo, met hoofdletters. Control Hub wil minstens één verplicht veld: dat
is `bookingReference`, en alleen dat, want een annulering stuurt verder niets mee.
Elk ander verplicht veld, ook een veld dat OpenPlanner meestuurt, laat Webex Contact Center die
work items weigeren. Verwijder eigen velden of zet ze op Required No. Sla op en klik daarna
opnieuw op **Koppeling controleren**.

<!-- field: wxcc_flow -->
### De WxCC-flow van deze groep

Laat **Eigen WxCC-flow** leeg en de groep gebruikt de flow van OpenPlanner, die **Toepassen**
bij de contactcenterinrichting van de organisatie importeert en publiceert
([Koppelingen](organisation-integrations.md), *Inrichting*); die heeft de drie onderdelen
hieronder al. Vul hier alleen een flow in als de organisatie een eigen flow houdt: OpenPlanner
start het entry point van de groep daarop en importeert, publiceert of wijzigt hem nooit.

**Koppeling controleren** leest de flow achter het entry point van de asset en waarschuwt bij
drie onderdelen die de beheerder van het contactcenter in Flow Designer toevoegt:

1. **Routering naar de juiste wachtrij.** Voeg een flowvariabele `openplannerGroup` toe (type
   String) en een **Case** op `openplannerGroup` uit de gegevens van het work item, waarin
   OpenPlanner de *Routeringswaarde* van de groep meestuurt (de expressie staat in
   [Contactcenter inrichten](contact-center-setup.md), stap 5). Geef de Case per routeringswaarde
   een tak naar een **Queue Contact** met de wachtrij van die groep.
   Zonder komt elk work item van dit entry point in één wachtrij; dat is goed zolang maar één
   groep de asset gebruikt.
2. **Een tak voor de proef.** De controle stuurt een work item met `kind` = `probe`. Zet vóór
   de wachtrij een **Case** op `kind` met een tak `probe` die direct naar **End Flow** gaat.
   OpenPlanner beëindigt de proef zelf; zonder de tak kan een agent hem even zien.
3. **Screen Pop.** Voeg een **Screen Pop** toe met als URL `meetingLink`, zodat de agent het
   videogesprek met één klik opent.

Publiceer de flow en klik daarna opnieuw op **Koppeling controleren**.

<!-- field: wxcc_events -->
### Meldingen van WxCC terug naar OpenPlanner

OpenPlanner hoort dat een work item binnenkwam, werd aangenomen of beëindigd via een
**abonnement** op taakmeldingen bij Webex Contact Center, dat het webhookadres van OpenPlanner
aanroept. Is de proef aangemaakt maar kwam er geen *task:new* terug, kijk dan bij het onderdeel
**Webhooks** van dezelfde controle:

- *Er is geen actief abonnement*: de platformbeheerder voert `register-webhooks` uit op de
  server (runbook, paragraaf 4). De Service App heeft daarvoor de scope `cjp:config_write`
  nodig. WxCC zet een abonnement uit na herhaald mislukte meldingen; voer het dus opnieuw uit na
  een storing of een adreswijziging.
- *Testbericht naar wxcc* mislukt: het webhookadres (Systeemstatus, *Webhook-adres*) is niet
  bereikbaar vanaf internet, of de proxy weigert het verzoek. Herstel het adres of de proxy en
  voer daarna opnieuw `register-webhooks` uit.
- Beide in orde en toch geen melding: het abonnement hoort bij een andere organisatie of regio.
  Controleer of de regel over de regio in deze controle OK is en voer `register-webhooks` opnieuw uit.

<!-- field: wxcc_conversation -->
### Een gesprekstaak controleren

Is de *Soort taak in het contactcenter* van de dienst **Gesprek** (en staat de gesprekspagina aan
voor de installatie), dan loopt **Koppeling controleren** de eigen keten van het gesprek na in plaats van
die van het work item, en verstuurt geen proef: een proefgesprek zou bij een medewerker uitkomen.
Elke schakel is een regel met OK, Waarschuwing of Fout:

1. **De berichtenfunctie.** De API van het contactcenter laat niet zien of de functie aan staat,
   en de controle leest alleen, dus deze regel is altijd een waarschuwing dat hij niet gelezen
   is. Controleer het in Control Hub: **Contact Center** > **Digital settings** moet de custom
   channels tonen; staat het er niet, dan moet de leverancier de berichtenfunctie nog aanzetten
   voor de organisatie.
2. **Kanaal, asset en entry point.** Het kanaal van de dienst is een *Custom messaging*-kanaal
   (Control Hub > Contact Center > **Digital settings** > **Custom Channels**), een asset daarop
   heeft het business address van de dienst (**Assets**), en een actief entry point van dat type
   bedient de asset en start een flow (**Customer experience** > **Channels**).
3. **Het chatadres.** Het webhookadres van de asset is het chatadres van de organisatie bij
   OpenPlanner, `…/webhooks/contact-center/webex_cc/{organisatie}/messages`, en dat adres neemt een
   bericht aan dat met zijn geheim is ondertekend (in het onderdeel **Webhooks** van de controle). Maak het geheim bij *Chatberichten* op de kaart
   van het contactcenter ([Koppelingen](organisation-integrations.md)) en zet het adres en het
   geheim op de asset. Het adres bestaat alleen bij de eigen koppeling van de organisatie.
4. **Het abonnement op events.** Een actief abonnement wijst naar het eigen adres van de
   organisatie en bevat `task-message:appended` en `task-message:append-failed` (in het onderdeel
   **Webhooks**). Zonder die
   blijven berichten van de deelnemer op *Verzonden* staan en valt een bericht dat na het einde
   wordt geweigerd niet op.
5. **De flow.** De gepubliceerde flow van het entry point komt bij een *Custom messaging*-queue
   zonder eerst een berichtstap: geen begroeting, geen wachten op een eerste bericht. Een
   berichtstap die OpenPlanner niet bereikt, beëindigt het gesprek voordat iemand het ziet.
6. **Het team.** Die queue geeft zijn contacten aan een team dat in het contactcenter bestaat.
7. **De medewerkers.** Medewerkers van dat team kunnen een gesprek aannemen: hun multimediaprofiel
   (hun eigen, anders dat van het team) staat *Custom messaging* toe. De controle kijkt ook of hun
   sessies van de afgelopen dagen (platforminstelling *Sessies van medewerkers die de controle van
   een gesprek bekijkt*, standaard 7) waren aangemeld voor het kanaal; geen enkele is een
   waarschuwing, want medewerkers melden zich soms aan zonder.

Een regel die zegt dat iets *niet kon worden gelezen* is een waarschuwing, nooit OK: het
contactcenter gaf op die vraag geen antwoord. Er wordt niets gemaakt dat een medewerker ziet, en
de testberichten gaan alleen naar het eigen adres van OpenPlanner.

<!-- field: wxcc_channel -->
### WxCC work item-kanaal

De naam van het kanaal voor work items in Webex Contact Center, zoals de beheerder van het
contactcenter het heeft ingericht ([Contactcenter inrichten](contact-center-setup.md), stap 2).

<!-- field: wxcc_routing_value -->
### Routeringswaarde voor de WxCC-flow

De waarde die de flow in Webex Contact Center gebruikt om de wachtrij te kiezen. Laat u het
veld leeg, dan stuurt het portaal het webadres van de groep mee. Vul alleen iets anders in als
de flow een andere waarde verwacht.

<!-- field: contact_center_task_kind -->
### Soort taak in het contactcenter

Wat een boeking of aanvraag bij het contactcenter wordt. **Werkitem** is de standaard: de
medewerker ziet de velden van de boeking en de vergaderlink in het agent desktop. **Gesprek** maakt
in plaats daarvan een berichtentaak: de medewerker beantwoordt de deelnemer in een gesprek in het
agent desktop, en het eerste bericht noemt de afspraak (referentie, voornaam, tijd, de naam van de
dienst en de vergaderlink). De keuze **Gesprek** verschijnt alleen op een installatie waar de host
de gesprekspagina heeft aangezet (de platforminstelling *embedded_call_enabled*), en vraagt de
berichtenfunctie en een berichtenkanaal in het beheer van het contactcenter; zonder die weigert het
contactcenter de taak, zegt de tijdlijn dat, en komt er geen werkitem voor in de plaats. Het
contactcenter bewaart zelf een transcript van een gesprek; de verwijdering van OpenPlanner
reikt daar niet. Een andere keuze geldt alleen voor nieuwe taken; bestaande taken houden het soort
waarmee ze zijn gemaakt.

De keuze **Gesprek** geldt alleen zolang de gesprekspagina voor de installatie aanstaat: zolang
die uit staat maakt een dienst die op Gesprek staat werkitems, en het formulier zegt dat naast
de keuze. Dat geldt ook voor een soort die via een configuratie-import binnenkwam: de import
laat het staan en het gaat gelden zodra de schakelaar aangaat.

<!-- field: wxcc_sample_flow -->
### Voorbeeldflow om te importeren

In plaats van de flow met de hand te bouwen kunt u er een laten genereren. Een beheerder op de
host draait `python -m app.cli wxcc-sample-flow --group <webadres>` (met `--queue WAARDE=QUEUE`
per routeringswaarde en `--fallback-queue` voor de standaardtak). Het resultaat is een bestand
voor **Control Hub → Contact Center → Customer experience → Flows → Import**. De flow heeft de
variabele `openplannerGroup`, een tak voor soort `probe` die het controle-item weghoudt bij de medewerkers, een Screen Pop met de vergaderlink en een tak met een queue
per routeringswaarde van de groepen met dit business address. Controleer na het importeren de
queues, valideer, publiceer en koppel de flow aan het entry point; druk daarna op **Koppeling
controleren**. Het diagram en de details staan in `docs/wxcc-sample-flow.md`.

<!-- field: trial_call_enabled -->
### Proefgesprek voor de deelnemer

Met **Ja** kan de deelnemer vóór de afspraak uitproberen of camera, microfoon, luidsprekers en
browser werken. De deelnemer zit er alleen in; er komt niemand van het team in en er wordt geen
taak aangemaakt. De link staat in de bevestiging, de herinnering, op de afspraakpagina en op de
pagina voor het gesprek. Er zijn twee soorten, afhankelijk van hoe de deelnemers van het team in
het gesprek komen (*Hoe de deelnemer in het gesprek komt*):

- **In een eigen pagina van uw organisatie:** het proefgesprek draait in die pagina, in de browser
  van de deelnemer, en maakt geen Webex-meeting. Het toont de apparaatcontrole en een
  **echotest**: de deelnemer zegt een zin, hoort de opname terug en zegt of hij of zij zichzelf
  goed hoorde. De opname blijft in de browser en is weg zodra de pagina sluit. Er is geen
  Webex-host voor nodig en de twee instellingen hieronder gelden er niet. Hoe lang de opname duurt,
  is de instelling van de organisatie *Duur van de opname van de echotest*.
- **Via de eigen pagina van Webex:** een echte Webex-meeting, op dezelfde Webex-site als het
  gesprek zelf. Het werkt alleen met een **Webex-host**. Het proefgesprek gebruikt de Webex-site
  van de host: die moet toestaan dat deelnemers vóór de host binnenkomen. Of dat zo is, ziet u bij
  **Koppeling controleren**.

<!-- field: trial_call_minutes -->
### Proefgesprek blijft open (minuten)

Hoe lang één proefgesprek openstaat, van 10 tot 60 minuten. Standaard 30. Daarna wordt de
Webex-meeting verwijderd; de deelnemer kan een nieuw proefgesprek openen. Geldt alleen voor een
proefgesprek dat een Webex-meeting is, niet voor het testgesprek in de eigen pagina van de
organisatie.

<!-- field: trial_calls_per_booking -->
### Proefgesprekken per afspraak

Hoe vaak één afspraak een proefgesprek mag openen, van 1 tot 5. Standaard 3. Elk proefgesprek is
een meeting in Webex; met dit getal kan één afspraak er niet onbeperkt aanmaken. Geldt alleen voor
een proefgesprek dat een Webex-meeting is, niet voor het testgesprek in de eigen pagina van de
organisatie, dat er geen maakt en herhaald kan worden.

<!-- field: join_client -->
### Hoe de deelnemer in het gesprek komt

Bepaalt hoe de deelnemer van dit team in het gesprek komt: via een pagina van Webex of in een
pagina van uw organisatie zelf. **Direct in de browser** (standaard) opent meteen de webversie van
Webex: op een computer hoeft de deelnemer niets te installeren en ziet de vraag "app of browser"
niet. **Webex laat de deelnemer kiezen** geeft Webex' eigen pagina, met de keuze tussen de app en de
browser; kies dit als uw deelnemers de Webex-app gebruiken of als uw organisatie dat zo wil. Op een
telefoon of tablet vraagt Webex in beide gevallen om de Webex-app: een webversie is daar niet
beschikbaar. **In de eigen pagina van de organisatie** laat de deelnemer het gesprek voeren in onze
gesprekspagina, in de huisstijl van uw organisatie; de deelnemer verlaat die pagina niet voor Webex,
tenzij u hieronder een andere weg toestaat. Het medewerkersdeel verandert niet: uw medewerkers
openen de vergadering vanuit de taak, zoals altijd.

De derde keuze is alleen te kiezen als de beheerder van de installatie de gesprekspagina heeft
aangezet (de platforminstelling *embedded_call_enabled*; op een productie-installatie kan dat pas
nadat de host heeft vastgelegd dat aan de voorwaarden voor productiegebruik is voldaan), en pas
nadat de controle van de Service App op **Koppelingen** een gast bij het videoplatform heeft kunnen aanmaken (de gastrechten van de
Service App). Heeft de organisatie een eigen, volledige Webex-koppeling, dan maakt die de gasten
aan en telt de controle van die eigen Service App, op het tabblad **Koppelingen** van de
organisatie; de controle van de installatie telt dan niet. Dat is nodig voor het hele team: zonder die rechten kan geen deelnemer meedoen. Staat
de platforminstelling later uit, dan blijft uw keuze staan, maar de deelnemers van dit team worden
dan voorlopig doorgestuurd naar Webex, direct in de browser. De teksten in de bevestiging, op de pagina voor het gesprek en op de proefgesprekpagina
volgen deze keuze. Webex kan het gedrag van de directe browserlink zelf wijzigen; ziet de deelnemer
toch de keuze tussen app en browser, zet het dan op **Webex laat de deelnemer kiezen**.

Een dienst die de gesprekspagina gebruikt krijgt vergaderingen zonder de eigen chat van het
videoplatform (ook het proefgesprek), omdat de chat naast de pagina van onszelf is. Het
proefgesprek van zo'n dienst opent op de gesprekspagina. De koppelingscontrole meldt voor zo'n
dienst ook of de ondertitelingsoptie (closed captions) van de site aanstaat (een waarschuwing
als dat niet zo is). Dat zegt niet of live ondertiteling in de gesprekspagina werkt: dat
probeert u in een echt gesprek. *Gesprek* als soort
taak kan alleen worden gekozen voor een dienst die de gesprekspagina gebruikt; zolang de dienst
die niet gebruikt, worden er werkitems gemaakt.

**De wachtkamer.** Na de klik op deelnemen wacht de deelnemer tot een medewerker hem of haar
binnenlaat. De wachtkamer toont het eigen beeld groot, de afspraak (wanneer en welk team), hoeveel
minuten het nog duurt tot de afspraak begint en dat nog niemand de deelnemer ziet of hoort. Duurt
het langer dan de instelling van de organisatie *Minuten na het begin van de afspraak voordat de
wachtkamer de contactgegevens toont* (standaard 5, van 1 tot 30), dan zegt de pagina dat het langer
duurt dan normaal en toont zij de contactgegevens van de organisatie. Wie op **De wachtkamer
verlaten** of **Gesprek verlaten** drukt, krijgt eerst de vraag of dat echt de bedoeling is. In het
gesprek kan de deelnemer onder **Apparaten** met **Eigen beeld** het eigen beeld verbergen; de camera blijft dan aan. Op
een rechtop gehouden telefoon staat het eigen beeld onder dat van de medewerker, niet eroverheen. Opent de
deelnemer de link in de ingebouwde browser van een mail- of social-media-app, waar camera en
microfoon vaak niet werken, dan legt de pagina uit hoe de link in Safari of Chrome te openen.

**De chat naast het gesprek.** Is de taak een *gesprek*, dan heeft de gesprekspagina een zijbalk met
de chat van die afspraak, in elke stap na het begin, ook als het beeld niet kan worden klaargezet
of de browser de camera of microfoon weigert: de deelnemer kan u altijd bereiken. De deelnemer
schrijft in het veld (Enter verstuurt, Shift en Enter maken een nieuwe regel) en ziet bij elk
bericht *Verzonden*, *Aangekomen* of *Niet aangekomen*; u antwoordt in het gesprek in Agent
Desktop. Uw berichten staan onder de naam van de medewerker die de taak heeft aangenomen, ingesteld
met de organisatie-instelling voor de naam van de medewerker in het gesprek (standaard de schermnaam, nooit de accountnaam
tenzij de organisatie dat koos), en onder het woord van de organisatie voor medewerkers als er geen
is. De zijbalk vraagt de deelnemer geen identiteitsnummers te schrijven; wat iemand schrijft wordt
niet gefilterd. De chat sluit als de afspraak voorbij is, als u het gesprek beëindigt of als het
platform een bericht weigert (na het einde): het veld maakt dan plaats voor een zin die zegt
waarom, en de berichten blijven leesbaar tot de gegevens van de boeking worden verwijderd. Het
contactcenter bewaart een eigen verslag, dat de verwijdering van OpenPlanner niet bereikt. Hoe
vaak de pagina naar nieuwe berichten kijkt en hoeveel berichten een deelnemer per minuut mag sturen
bepaalt de platformbeheerder (platform); het langste bericht de organisatie
(*Organisatie-instellingen*).

<!-- field: embedded_call_webex_option -->
### Weg naar Webex naast onze pagina

Alleen voor een team dat de eigen pagina van de organisatie gebruikt. Bepaalt of de deelnemer ooit
een weg naar de Webex-app krijgt naast onze gesprekspagina. **Nooit** (standaard): de deelnemer ziet
geen weg naar Webex; lukt het gesprek niet, dan kan de deelnemer het opnieuw proberen of u bellen.
**Alleen als onze pagina het gesprek niet kan geven**: na een mislukte verbinding, of in een browser
die de pagina niet kan draaien, verschijnt de link "op een andere manier deelnemen". **Altijd, ook
voor het deelnemen**: die link staat er ook voordat de deelnemer begint. De link leidt naar de
webversie van Webex en noemt Webex niet bij naam.

De eerste keuze, **Zoals de organisatie**, is de standaard: de waarde die uw organisatie heeft
ingesteld geldt voor dit team, en de keuze toont wat die waarde nu is. Kies een andere waarde om er
een voor dit team alleen in te stellen; een latere wijziging van de waarde van de organisatie bereikt
het team dan niet meer. Het veld staat er zodra de eigen pagina van de organisatie te kiezen is, dus
u stelt beide in één keer in. Het werkt alleen voor een team dat de eigen pagina van de organisatie
gebruikt.

'Nooit' verbergt het aanbod en sluit de link, maar het is geen slot: de pagina heeft het adres van
de vergadering nodig om deel te nemen, dus een deelnemer die weet waar te kijken kan toch een weg
naar de Webex-app vinden.

<!-- field: offer -->
### Aanbod per tijdblok

Bij elk tijdblok van de bezetting kiest u wat deelnemers in dat blok kunnen: **Afspraken** (de
tijdslots van het blok, de standaard), **Direct gesprek** (meteen een videogesprek starten,
zonder afspraak; het blok levert dan geen tijdslots) of **Afspraken en direct gesprek**. Een
afwijkende bezetting voor één dag heeft dezelfde keuze.

Tijdens een blok met medewerkers dat directe gesprekken aanbiedt, toont de afsprakenpagina de
knop **Nu een gesprek starten**. Buiten zulke blokken, op feestdagen of tijdens een noodsluiting
verdwijnt die knop vanzelf. De groep zelf heeft geen aan/uit-schakelaar meer: het aanbod staat
bij de tijdblokken, zodat een team bijvoorbeeld 's ochtends directe gesprekken aanneemt en
's middags afspraken.

<!-- field: not_picked_up_minutes -->
### Niet opgepakt na

Hoe lang een gesprek mag wachten zonder dat een medewerker het oppakt, van 1 tot 120 minuten.
Daarna valt het op in de overzichten. Een direct gesprek dat zo lang wacht, telt ook niet meer
mee voor het maximum hieronder.

<!-- field: direct_call_max_concurrent -->
### Maximaal aantal directe gesprekken tegelijk

Hoeveel directe gesprekken tegelijk open mogen staan: wachtend of in gesprek met een
medewerker. Meestal is dat het aantal medewerkers dat directe gesprekken aanneemt. Is het
maximum bereikt, dan ziet de deelnemer dat alle medewerkers bezet zijn, met de keuze het later
opnieuw te proberen of een afspraak te maken.

Leeg betekent geen grens: Webex Contact Center verdeelt dan alle gesprekken. Geplande afspraken
tellen niet mee; die worden al door de tijdslots begrensd.

<!-- field: embedding_enabled -->
### Insluiten op websites

Met **Ja** kan de groep ook als widget op de website van de organisatie staan, naast de eigen
pagina van de groep. Dat werkt alleen op de websites die de organisatie heeft toegestaan onder
[Insluiten op websites](embedding.md). Met **Nee** (de standaard) is de groep alleen via haar
eigen pagina te boeken, ook als de widget op een toegestane website staat.

## Koppeling identiteitsprovider

De **IdP-waarde** is de naam waarmee de identiteitsprovider deze groep noemt in een recht,
bijvoorbeeld `openplanner:group_admin:org-a/balie`. Een nieuwe groep begint met de code
van het webadres als waarde. Alleen een organisatiebeheerder of de superuser wijzigt de
waarde; het formulier waarschuwt hoeveel medewerkers toegang verliezen tot de
identiteitsprovider de nieuwe waarde stuurt. De volledige lijst staat op **Koppeling
identiteitsprovider**.

<!-- field: idp_key -->
### IdP-waarde

De naam waarmee de identiteitsprovider deze groep noemt in een recht, bijvoorbeeld
`balie` in `openplanner:group_admin:org-a/balie`. Kleine letters, cijfers en
koppeltekens; uniek binnen de organisatie. Een nieuwe groep begint met de code van het
webadres. Wijzigt u de waarde, dan verliezen de medewerkers met een recht op de oude waarde hun
toegang tot de identiteitsprovider de nieuwe stuurt; het formulier telt hoeveel dat er zijn.

## Groep archiveren

Onderaan de instellingen staat **Groep archiveren…**, alleen voor wie groepen mag archiveren
(organisatiebeheerder of superuser; het recht `group.delete` staat los van het wijzigen van
instellingen). De bevestigingspagina zegt wat er gebeurt en vraagt u de naam van de groep over
te typen; zonder recente login vraagt het portaal eerst opnieuw om in te loggen.

Na het archiveren:

- geven de pagina `/g/<webadres>` en de widget meteen "niet gevonden"; nieuwe afspraken zijn niet
  meer mogelijk;
- verdwijnt de groep uit het overzicht, de lijsten en de menu's. Onder **Groepen** toont het
  filter *Alleen gearchiveerde groepen* hem nog, alleen-lezen: elke wijziging wordt geweigerd;
- blijft het webadres gereserveerd, zodat een nieuwe groep het niet kan overnemen;
- blijven afspraken uit het verleden tot de gewone opruimtermijn; daarna wist het portaal de
  groep vanzelf. Het logboek houdt het webadres.

Archiveren kan niet zolang er afspraken in de toekomst staan. Sluit de groep dan eerst
(**Sluiting**), laat deelnemers verzetten of annuleren, of annuleer de afspraken vanuit het
sluitingsscherm, en archiveer daarna. Archiveren is niet ongedaan te maken in het portaal.
