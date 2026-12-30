# Organisatie-instellingen

Een organisatie kan haar eigen tijdnotatie, tijdzone en termijnen instellen. U opent het scherm
via **Organisaties → organisatie → Overzicht → Instellingen**. Organisatiebeheerders
wijzigen de instellingen van hun eigen organisaties; de superuser kan die van elke organisatie
wijzigen.

Zonder eigen waarde volgt een organisatie de waarde van het platform, die de superuser instelt
op **Geavanceerde instellingen**. De bron onder **Technische gegevens** bij elke rij laat zien welke geldt: **Organisatie** of
die van het platform (standaardwaarde, beheerportaal of omgeving).

De instellingen staan per onderwerp bij elkaar (weergave, medewerkers, planner, bevestiging en
zo verder). Bovenaan staat *Op deze pagina* om naar een onderwerp te springen; één knop *Opslaan*
bewaart alle onderwerpen samen.

## De instellingen

- **Tijdnotatie**: hoe kloktijden worden geschreven: 24 uur (`15:05`), 12 uur (`3:05 PM`) of
  zoals de taal het doet. Dit geldt voor de boekingspagina's, de kalender op websites, de mails
  en sms'jes van de groepen van de organisatie, en voor de pagina's van haar beheerders.
- **Tijdzone beheerportaal**: de tijdzone van tijden op de beheerpagina's, bijvoorbeeld
  `Europe/Amsterdam`. Elke groep houdt voor haar afspraken haar eigen tijdzone.
- **Toon "Afspraken via OpenPlanner" onderaan**: of de boekingspagina's en de e-mails aan
  deelnemers eindigen met het beeldmerk en de regel "Afspraken via OpenPlanner". Het eigen logo
  en de naam van de organisatie blijven in de kop staan; de platte-tekstversie van een e-mail
  krijgt de regel nooit. `true` of `false`.
- **Dienst met video: een boeking terwijl de verbinding niet werkt** (`video_unavailable_policy`):
  wat er gebeurt als iemand een dienst met een Webex-host boekt terwijl de verbinding niet werkt.
  **Weigeren** (standaard) toont geen tijden en zegt dat boeken tijdelijk niet kan; **boeken en
  waarschuwen** neemt de boeking aan en schrijft een systeemgebeurtenis voor de planners, die de
  vergadering opnieuw proberen zodra de verbinding werkt. De controle zelf uitzetten kan niet
  (ADR 0139).
- **Medewerker inactief na**: dagen zonder inlog waarna iemand op het scherm **Medewerkers** als
  inactief wordt gemarkeerd.
- **Tekorten vooruitkijken**: hoeveel dagen vooruit de melding over tekorten op groepspagina's
  kijkt.
- **Verzoek om opnieuw te boeken vervalt na** en **Herinnering om opnieuw te boeken**: als een
  planner deelnemers vraagt een nieuwe tijd te kiezen, hoe lang het verzoek openstaat en wanneer de
  ene herinnering gaat. De herinnering moet vóór het vervallen komen.
- **Gegevens bij een sluiting uiterlijk verwijderd na** (30 tot 180 dagen, standaard 90) en
  **Melding aan beheerders vóór dat maximum** (3 tot 28 dagen, standaard 14): het aantal dagen na
  de oorspronkelijke afspraak waarna de gegevens van een door een noodsluiting opgeschorte afspraak
  uiterlijk verdwijnen, ook zolang de sluiting geen einde heeft, en hoeveel dagen daarvoor het
  auditlogboek van het team de melding toont. Het maximum kan niet worden uitgezet.
- **Doel voor de wachttijd** (1 tot 60 minuten, standaard 5) en **Melding bij wachttijd boven**
  (2 tot 60 minuten, standaard 8): voor groepen met een eigen wachtrij. De widget *Wachtrij in
  mijn groepen* op het overzicht zegt of de langste wachttijd binnen het doel blijft; komt die
  boven de grens, dan krijgen wie de wachtrij bedienen één melding, die verdwijnt als de
  wachttijd weer onder de grens is. Het doel mag niet boven de grens liggen.
- **Nooit een melding tot en met** (5 tot 200 nieuwe boekingen per dag, standaard 20) en **Melding
  bij meer dan** (2 tot 10 keer het gebruikelijke aantal, standaard 3): wanneer een groep zo veel
  nieuwe boekingen krijgt dat er een melding komt, omdat een bot plaatsen vol kan boeken. Beide
  grenzen moeten overschreden zijn. Gebruikelijk is een gewone dag in de vier weken ervoor.
- **Wachttijd voor de melding bij het proefgesprek** (1 tot 30 minuten, standaard 3): hoe lang na
  het volgen van de link van het proefgesprek de afspraak meldt dat niemand het gesprek is
  binnengekomen. Zie *Verloop* bij de afspraak.
- **Webex-host voor proefgesprekken** en **Webex-site voor proefgesprekken**: een eigen account, en
  zo nodig de site daarvan, waarop alle proefgesprekken van de organisatie staan. Gebruik dit als
  deelnemers bij een afspraak in de lobby moeten wachten, maar bij een proefgesprek direct naar
  binnen moeten kunnen. Een proefgesprek op dit account gaat op slot zodra de deelnemer binnen is,
  zodat niemand anders erbij kan; wie wegvalt, opent een nieuw proefgesprek. Kan het account geen
  proefgesprek maken, dan is er geen: het gaat nooit naar de host van het team. Leeg betekent dat
  de eigen host van elk team de proefgesprekken maakt. Druk na een wijziging op **Webhooks
  registreren** en op **Koppeling controleren**.
- **Wijzigingsverzoeken door een bot (met afspraakcode)** en **Tijd om een wijzigingsverzoek te
  bevestigen** (10 tot 1440 minuten, standaard 60): of een bot van het contactcenter voor een
  beller mag vragen een afspraak te annuleren of te verplaatsen. De beller noemt daarvoor het
  telefoonnummer en de afspraakcode van acht cijfers samen; die code staat dan op de
  boekingspagina en in de bevestiging, de wijziging en de herinnering. Er verandert pas iets als
  de deelnemer het verzoek via de eigen mail of sms bevestigt, binnen de ingestelde tijd. Staat
  de instelling uit, dan weigert de koppeling verzoeken en vervallen open verzoeken.
- **Rustperiode na een wijzigingsverzoek** (1 tot 1440 minuten, standaard 10): nadat een
  verzoek een afspraak heeft bereikt, krijgt de deelnemer in deze periode geen nieuw bericht voor
  diezelfde afspraak, ook niet als de bot opnieuw vraagt. Kan niet worden uitgezet.
- **Privacyverklaring (adres)**: het https-adres van de privacyverklaring van de organisatie, hoogstens
  2.048 tekens, met een hostnaam (geen IP-adres en niet `localhost`). De gesprekspagina linkt ernaar bij de regel dat een externe videodienst het gesprek
  verzorgt (de link opent in een nieuw tabblad). In die verklaring staat welke dienst dat is: de
  pagina zelf noemt hem niet. Leeg: de pagina toont de regel zonder link.
- **Langste chatbericht dat een deelnemer op de gesprekspagina mag sturen, in tekens** (200 tot
  4.000, standaard 1.000): het aantal tekens van één bericht dat een deelnemer in de chat naast het
  gesprek mag sturen. De chat bestaat alleen voor een dienst die de gesprekspagina gebruikt en
  waarvan de taak bij het contactcenter een gesprek is. Een bericht van de medewerker wordt niet door dit
  aantal ingekort. De platformbeheerder stelt in hoeveel berichten een deelnemer per minuut mag sturen.
- **Minuten na het einde van een afspraak dat de link naar het gesprek nog werkt** (0 tot 30,
  standaard 5): zo lang na het einde van het tijdslot opent de link uit de e-mail nog het gesprek,
  in de eigen gesprekspagina of bij de videodienst. Daarna zegt de pagina dat het gesprek voorbij
  is. Een direct gesprek (zonder afspraak) houdt 30 minuten na zijn nominale einde aan, omdat een
  medewerker het later kan aannemen.

## Een instelling wijzigen

Vul de nieuwe waarden in en kies **Opslaan** onderaan; alleen de waarden die afwijken van de
huidige worden opgeslagen, en ze gelden binnen ongeveer tien seconden.
**Platformwaarde gebruiken** haalt de waarde van de organisatie weg. Voor een wijziging moet u
kort geleden zijn ingelogd. Elke wijziging staat in het auditlog met de oude en de nieuwe
waarde.

Een beheerder die bij precies één organisatie hoort, ziet tijden in de notatie en tijdzone van
die organisatie. De superuser, en wie meer dan één organisatie beheert, ziet de waarden van het
platform.
