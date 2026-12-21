# Wachtrij

Bij een groep met de **eigen wachtrij van OpenPlanner** pakken medewerkers videoafspraken op in
dit scherm, in plaats van in het contactcenter. U opent het via **groep → Agenda → Wachtrij**.
Medewerkers, groepsbeheerders en organisatiebeheerders van de groep zien het; wie alleen de
wachtrij mag openen, komt via het tabblad **Agenda** direct hier. Bij een groep die met het
contactcenter werkt, bestaat dit onderdeel niet.

## Wat u ziet

De afspraken van vandaag die binnenkort beginnen (zie **Zichtbaar in de wachtrij** bij de
groepsinstellingen) of nog bezig zijn. Per afspraak: de tijd, de voornaam van de deelnemer,
het afspraaknummer en de status:

- **Nog niet begonnen**: de deelnemer is nog niet in het gesprek.
- **Deelnemer wacht**: de deelnemer zit in het gesprek en wacht op een medewerker.
- **Opgepakt door een collega** of **Door u opgepakt**.
- **Bij het contactcenter**: het contactcenter heeft dit werk en een medewerker daar handelt het
  af. U kunt het hier niet oppakken. Geeft het contactcenter het terug, dan staat het weer open.
- **Niet opgepakt**: niemand heeft de afspraak opgepakt binnen de tijd die bij de groep is
  ingesteld. OpenPlanner legt dat per afspraak één keer vast als systeemgebeurtenis
  `queue.not_picked_up` in het auditlog, en het overzicht telt deze afspraken per groep.

Direct gesprekken staan in dezelfde lijst, met **Direct gesprek** onder de tijd. U ziet nooit
het e-mailadres of telefoonnummer van de deelnemer.

Bij de status staat ook hoe het met de videolink staat: **Videolink wordt klaargezet** zolang
het gesprek nog wordt aangemaakt, en **Videolink mislukt** als dat niet is gelukt. Staat er
niets, dan is de link klaar.

De lijst ververst zichzelf om de paar seconden (de beheerder stelt het interval in). U hoeft
niet te herladen; met **Vernieuwen** kan het ook met de hand. Een nieuwe of wachtende
deelnemer wordt voorgelezen door de schermlezer.

**Pauzeer verversen** zet het vragen van de pagina stil tot u **Hervat verversen** kiest, en de pagina zegt dat in woorden zolang het verversen stilstaat. Kon de pagina drie keer achter elkaar niet worden bijgewerkt, dan staat er in woorden dat wat u ziet verouderd kan zijn, en wordt dat één keer voorgelezen.

## Een afspraak oppakken

Kies **Volgende oppakken**. U krijgt de deelnemer die het langst wacht; wacht er niemand, dan
de afspraak die het eerst begint. Zo krijgt elke deelnemer de eerste vrije medewerker.

Daarna ziet u de knop **Deelnemen aan het gesprek**. Die link ziet alleen u: zo beginnen twee
collega's nooit tegelijk aan hetzelfde gesprek. Was een collega u net voor, dan ziet u "Al
opgepakt door een collega" en kunt u de volgende oppakken.

De pagina van de opgepakte afspraak laat zien waar de deelnemer is (nog niet in het gesprek,
wacht in de wachtruimte, gesprek bezig) en ververst zichzelf. De deelnemer ziet op zijn beurt
meteen dat een medewerker het gesprek heeft aangenomen.

Is de videolink mislukt, dan staat dat op deze pagina, met een link naar de tijdlijn van de
afspraak voor wie die mag zien. De deelnemer ziet dezelfde boodschap en het advies een
afspraak te maken. Geef de afspraak vrij.

Staat **Medewerkers mogen zelf een afspraak kiezen** aan bij de groep, dan staat bij elke vrije
afspraak ook een knop **Oppakken**.

## Vrijgeven

Lukt het gesprek niet, bijvoorbeeld door een technisch probleem, kies dan **Vrijgeven**. De
afspraak staat dan weer in de wachtrij. Een groepsbeheerder kan ook de afspraak van een
collega vrijgeven, bijvoorbeeld als die collega weg moest.

Oppakken en vrijgeven staan in het auditlog, met uw naam en het afspraaknummer.

## Terugval

Een groep met het contactcenter kan terugvallen op deze wachtrij (instelling *Terugval als het
contactcenter uitvalt*). Afspraken die zo binnenkomen, hebben het label **Terugval**. Zolang de
hele groep terugvalt, staat bovenaan een banner; met **Terugval beëindigen** gaan afspraken die
nog niet zijn opgepakt alsnog naar het contactcenter.
