# Organisatie

Een organisatie is een klant van de installatie: ze heeft eigen groepen, een eigen huisstijl,
eigen kanalen en eigen beheerders. Alles van één organisatie staat op haar eigen pagina, met
tabbladen. U opent die via **Beheren → Organisaties**. Wie precies één organisatie mag openen
(een organisatiebeheerder of een auditor van één organisatie), komt direct op die pagina; de
superuser en wie meer organisaties beheert, kiezen eerst uit de lijst.

Welke tabbladen u ziet, hangt af van uw rechten. Een tabblad dat u niet mag gebruiken, staat
er niet.

## De lijst

De lijst **Organisaties** toont naam, webadres en standaardtaal van elke organisatie in uw
bereik. De naam opent de pagina van de organisatie; **Groepen** opent de lijst Groepen,
beperkt tot die organisatie. Alleen de superuser kan een organisatie aanmaken.

## Tabbladen

- **Overzicht**: de checklist **Klaar om te boeken** (een kanaal dat kan versturen, een eigen
  huisstijl en contactalternatieven voor een sluiting; elke regel linkt naar het tabblad waar u
  het regelt, als u dat mag openen), de groepen van de organisatie waar u rechten op heeft, en
  het profiel (naam, webadres, standaardtaal). De superuser wijzigt naam en taal met **Naam en taal wijzigen**;
  het webadres ligt vast. Onder dit tabblad staan drie onderdelen:
  - **Instellingen**: tijdnotatie, tijdzone en termijnen van de organisatie
    ([uitleg](organisation-settings.md)).
  - **Instructievideo**: de video, ondertiteling en tekst die het proefgesprek uitleggen
    ([uitleg](organisation-instruction.md)).
  - **Teksten**: de eigen bewoording van de pagina's en berichten aan deelnemers
    ([uitleg](organisation-texts.md)).
  - **Inbedding**: op welke websites de widget van de organisatie mag staan
    ([uitleg](embedding.md)).
  - **Koppelingen**: de mailserver, de sms-gateway, het contactcenter en de meldingen aan het
    team, met de volgorde waarin u ze test ([uitleg](organisation-integrations.md)); alleen de
    superuser.
- **Huisstijl**: naam, logo, kleuren en lettertypen van de afspraakpagina's
  ([uitleg](branding.md)); alleen de superuser.
- **Contact**: de contactalternatieven die deelnemers zien bij een sluiting
  ([uitleg](organisation-contacts.md)).
- **Feestdagen**: welke feestdagkalenders de groepen van de organisatie volgen. De kalenders
  zelf beheert de superuser onder **Platform → Feestdagkalenders**.
- **Noodsluiting**: alle teams van de organisatie in één keer sluiten en weer openen, en de
  scenario's daarvoor ([uitleg](closure-scenarios.md)).

Het pad bovenaan elke pagina (**Organisaties › organisatie**) en op de pagina van een groep
(**Groepen › organisatie › groep**) laat zien waar u bent; elke stap is een link.

## Organisatie verwijderen

**Opnieuw inloggen.** Dit is nodig voor een organisatie verwijderen. U moet kort geleden zelf uw
wachtwoord of tweede factor hebben ingevoerd, ook als u al in het portaal werkt. Zo kan iemand met
een gestolen sessie dit niet doen. U gaat eerst naar het inlogscherm, of de pagina toont **Opnieuw
inloggen**: gebruik dat voordat u het formulier invult. De login telt daarna 60 minuten, tenzij de
superuser een kortere tijd koos.
Heeft uw installatie gekozen wie zulke wijzigingen goedkeurt, dan wachten de meeste daarna op
[Goedkeuringen](approvals.md).

Onderaan het bewerkformulier staat **Organisatie verwijderen…**, alleen voor de superuser
(het recht `organisation.delete` staat los van het beheren van organisaties). De
bevestigingspagina zegt wat er gebeurt en vraagt u de naam van de organisatie over te typen;
zonder recente login vraagt het portaal eerst opnieuw om in te loggen.

Verwijderen kan alleen als de organisatie leeg is: geen groepen (gearchiveerde meegerekend; die
verdwijnen vanzelf na de wistermijn) en geen API-clients. De pagina zegt wat er nog in de weg
staat en linkt ernaar.

Met de organisatie verdwijnen haar huisstijl, kanalen en hun geheimen, websites voor de widget,
contactopties, teksten, instellingen, sluitingsscenario's en identity providers. Beheerders
houden hun rol bij de identity provider, maar een rol die deze organisatie noemt geeft geen
rechten meer. Het logboek houdt het webadres als tekst. Verwijderen is niet ongedaan te maken.
