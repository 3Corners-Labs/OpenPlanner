# API-koppelingen

Bots van het contactcenter, zoals de Webex AI Agent, gebruiken de machine-API om vrije tijden
op te vragen. Op dit scherm bepaalt de superuser welke bots mogen koppelen en wat elke bot mag
bereiken. U opent het met **API-koppelingen** in het menu. Alleen de superuser ziet het. Een
bot ziet nooit persoonsgegevens. Hoe een bot koppelt, staat in `docs/agent-api.md`.

## Schakelaars

- **API aan** is de noodstop. Staat die uit, dan worden er geen tokens meer uitgegeven en
  bestaande tokens (hoogstens 10 minuten geldig) worden meteen geweigerd, voor alle bots.
- **Documentatie publiceren** maakt de OpenAPI-specificatie en de documentatiepagina
  bereikbaar. Het adres staat naast de schakelaar. Staat die uit, dan zijn ze niet bereikbaar.

Is de API in de omgeving niet ingeschakeld, dan zegt het scherm dat. U kunt clients alvast
voorbereiden; ze werken zodra de beheerder van de server de API inschakelt.

## De lijst

Elke client heeft een rij met zijn naam en client-ID, zijn organisatie en teams, zijn rechten,
of hij aan staat, tot wanneer zijn secret geldig is en wanneer hij voor het laatst een token
vroeg. **Verloopt binnenkort** verschijnt als het secret binnen 30 dagen afloopt. Een naam
leidt naar de pagina van de client.

Boven de tabel zoekt u op naam of client-ID en, bij clients van meer organisaties, kiest u een
organisatie. Het aantal zegt hoeveel clients er passen en hoeveel er in totaal zijn. De
zoektekst komt niet terug op het scherm; de pagina meldt alleen dat er gezocht wordt.

## Een nieuwe client

Kies **Nieuwe API-client**.

<!-- field: name -->
### Naam

Voor uzelf: bijvoorbeeld de naam van de bot in Webex. Hoogstens 80 tekens.

<!-- field: organisation -->
### Organisatie

Een client hoort bij één organisatie. Dat kan later niet meer veranderen.

<!-- field: lifetime_days -->
### Geldigheid van het secret

Hoe lang het client-secret geldig is: 90, 180 (standaard) of 365 dagen. Maak vóór het einde een
nieuw secret; daarna geeft de API geen tokens meer aan deze client.

<!-- field: scopes -->
### Rechten

Wat de client mag doen. Minstens één is nodig:

- **Vrije tijden lezen** (`availability:read`): vrije tijden van groepen opvragen.
- **Gebruikscijfers per uur lezen** (`reports:read`): de aantallen en sommen van de rapporten voor de groepen van de client, zoals in `docs/reporting-api.md`. Kleine aantallen worden weggelaten en er zijn geen persoonsgegevens.
- **Lezen of een groep videoafspraken kan aannemen** (`readiness:read`): een oordeel (`ready`, `not_ready`, `unverified`, `not_applicable`) met codes voor wat niet in orde is, zoals in `docs/agent-api.md` onderdeel 4a. Het leest de laatste koppelingscontrole en de worker; er staan geen persoonsgegevens, hostadressen of geheimen in het antwoord.
- **Annuleren of verplaatsen vragen** (`bookings:request_change`): de bot vraagt voor een beller een afspraak te annuleren of te verplaatsen, met het telefoonnummer en de afspraakcode samen. Het antwoord zegt nooit of die bij een afspraak horen; de deelnemer bevestigt de wijziging zelf. Werkt alleen als de organisatie wijzigingsverzoeken heeft aangezet (*Organisatie-instellingen*).
- **Configuratiepakket exporteren en importeren (hele installatie)**
  (`configuration:transfer`): geldt voor de hele installatie, ongeacht de organisatie van de
  client.

<!-- field: groups -->
### Teams

Optioneel. Vink de teams aan die de client mag bereiken. Niets aangevinkt betekent alle teams
van de organisatie.

<!-- field: networks -->
### Toegestane netwerken

Optioneel. Eén IP-adres of netwerk per regel, bijvoorbeeld de uitgaande adressen van uw
WxCC-regio. Leeg betekent elk adres.

Met **Client aanmaken** wordt de client geregistreerd. De volgende pagina toont het
**client-ID**, het **client-secret**, de einddatum en de **token-URL**. Het secret ziet u alleen
nu: kopieer het naar de kluis van het contactcenter. OpenPlanner bewaart alleen een hash. Zet
het secret nooit in een e-mail, chat of ticket. Kwijt? Maak dan een nieuw secret.

## Eén client

**Opnieuw inloggen.** Dit is nodig voor een client aanmaken of wijzigen, een nieuw secret geven,
of een client of de hele API aanzetten. Uitzetten vraagt dit nooit. U moet kort geleden zelf uw
wachtwoord of tweede factor hebben ingevoerd, ook als u al in het portaal werkt. Zo kan iemand met
een gestolen sessie dit niet doen. U gaat eerst naar het inlogscherm, of de pagina toont **Opnieuw
inloggen**: gebruik dat voordat u het formulier invult. De login telt daarna 60 minuten, tenzij de
superuser een kortere tijd koos.
Heeft uw installatie gekozen wie zulke wijzigingen goedkeurt, dan wachten de meeste daarna op
[Goedkeuringen](approvals.md).

De pagina van de client toont zijn organisatie, of hij aan staat, tot wanneer zijn secret
geldig is en wanneer hij voor het laatst een token vroeg.

- **Uitzetten** / **Aanzetten**: een client die uit staat krijgt geen tokens. Uitzetten trekt
  al zijn tokens meteen in.
- **Tokens intrekken**: trekt elk geldig token in; de bot vraagt dan een nieuw aan.
- **Nieuw secret maken**: kies een geldigheid, daarna ziet u het nieuwe secret één keer. Het
  oude secret en alle tokens werken meteen niet meer.
- **Wat de client mag bereiken**: wijzig naam, rechten, teams en netwerken en sla op. Een
  wijziging van rechten, teams of netwerken trekt de tokens van de client in. De organisatie
  blijft zoals ze is.

Noemt de toegang van de client een team dat is gearchiveerd, dan meldt de pagina dat. Zolang de
koppeling blijft staan, wordt het team niet gewist. Sla het formulier op of verwijder de client
om de koppeling te laten vervallen.

## De beheerclient

**Operations client** staat in de lijst als de serverbeheerder er een heeft ingesteld. Het is het
machineaccount van wie de installatie beheert. Deze client leest de status van de installatie,
maakt organisaties aan en nodigt de eerste beheerder uit van een organisatie die nog leeg is. Hij
kan geen teams, afspraken of deelnemersgegevens lezen.

De server legt het secret, de netwerken en de rechten vast; daarvoor is op de pagina dus geen
formulier. U kunt de client uit- en inschakelen en zijn tokens intrekken. Staat hij uit, dan
blijft hij uit na een herstart.

## Een client verwijderen

Een client kan alleen verwijderd worden als hij uit staat; de knop verschijnt pas dan.
Verwijderen wist de client met zijn tokens en teamkoppelingen. Het auditlog houdt zijn id.
