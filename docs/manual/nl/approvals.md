# Goedkeuringen

Sommige wijzigingen bepalen wie meekijkt of wie veel rechten heeft. Zo'n **ingrijpende wijziging**
kan wachten tot ze is goedgekeurd. Op dit scherm ziet de superuser wat er wacht, keurt het goed,
stopt het of voert het uit. U opent het met **Goedkeuringen** in het menu.

Zolang niemand heeft gekozen wie goedkeurt, wacht er niets. *Systeemstatus* zegt dat dan.

## Wie keurt goed

U kiest dit onder **Geavanceerde instellingen**, bij de sessies van het beheerportaal, met **Wie een
ingrijpende wijziging goedkeurt**.

- **Twee personen**: een andere superuser keurt elke wijziging goed. Dezelfde login
  kan dat niet, en een andere login met hetzelfde e-mailadres ook niet. OpenPlanner ziet twee
  logins, geen twee mensen: dat het echt twee mensen zijn, regelt u zelf. U kunt dit pas kiezen als
  er een tweede actieve superuser is met een eigen e-mailadres. De ontvangers van de meldingen
  krijgen ook dan een bericht met een link om de wijziging te stoppen.
- **Eén beheerder**: de wijziging wacht, standaard 24 uur. Alle ontvangers van
  de meldingen krijgen een bericht met een link waarmee ze de wijziging kunnen stoppen. Stopt
  niemand haar, dan mag ze doorgaan. Niemand anders heeft haar dan goedgekeurd, en zo staat het ook
  in de auditlog. U kunt dit pas kiezen als minstens één ontvanger van de meldingen van het platform
  heeft bevestigd (zie [Koppelingen](integrations.md)).

De keuze is in het portaal niet meer uit te zetten. Van twee personen naar één beheerder gaan, of de
wachttijd korter maken, is zelf een ingrijpende wijziging en wacht dus ook. De beheerder van de
server kan de keuze wel wijzigen; de ontvangers van de meldingen horen dat.

Kiest u twee personen terwijl er nog een wijziging van één beheerder wacht, dan vervalt die. Stel
haar opnieuw voor.

## Wat er wacht

- een logbestemming toevoegen, wijzigen, aan- of uitzetten of verwijderen;
- een ontvanger van de meldingen verwijderen, of de Webex-bot van de meldingen vervangen of
  verwijderen;
- de mailserver van het platform wijzigen of weghalen: de berichten over deze wijzigingen gaan
  daarlangs. Stel de mailserver dus in voordat u kiest wie goedkeurt;
- een identity provider of een e-maildomein toevoegen, wijzigen, aanzetten of verwijderen;
- wie superuser is: iemand uitnodigen, rechten geven, weer toelaten, een ander adres geven, opnieuw
  laten instellen of verwijderen;
- wijzigen welke inloggegevens welke rol geven;
- een API-client toevoegen, wijzigen, aanzetten of een nieuw secret geven, en de API aanzetten;
- een configuratiedocument inlezen dat iets van deze lijst doet, en een export met geheimen of
  zonder versleuteling;
- een organisatie verwijderen.

**Toegang afsluiten wacht nooit.** Iemand schorsen of uitschakelen, een identity provider of API-client
uitzetten of een secret intrekken gebeurt meteen. Dat geldt ook voor een noodsluiting en voor een extra ontvanger
van de meldingen.

## Zo gaat het

1. U vult het gewone formulier in en slaat op. De wijziging is dan nog niet gedaan: u komt op dit
   scherm en ziet haar staan.
2. Een andere superuser opent dit scherm, ziet wat er verandert en kiest **Goedkeuren** of
   **Stoppen**. Bij één beheerder loopt de wachttijd, vanaf het eerste bericht dat een ontvanger
   van het platform heeft bereikt.
3. Wie de wijziging voorstelde, kiest **Uitvoeren**. Pas dan verandert er iets. Een nieuw secret van
   een API-client ziet u dus op dat moment, één keer.

Goedkeuren en uitvoeren vragen dat u kort geleden zelf uw wachtwoord of tweede factor hebt ingevoerd.
Stoppen niet.

Weigert het scherm de wijziging bij het uitvoeren, bijvoorbeeld omdat een naam intussen bezet is, dan
blijft ze staan. Stop haar en stel haar opnieuw voor. Dat geldt ook als er intussen iets is veranderd
waardoor de wijziging niet meer is wat er is goedgekeurd, zoals het e-mailadres van de persoon.

Staat er bij een wijziging **Onderbroken**, dan stopte de server terwijl ze werd uitgevoerd. Kijk dan
zelf of ze is gedaan.

Eén persoon kan per dag 20 wijzigingen voorstellen. Zo raakt een bericht dat ertoe doet niet zoek.

Een geheim staat nooit op dit scherm: u ziet alleen dat er een nieuwe geheime waarde is. Klopt een
wijziging niet, of kent u haar niet, stop haar dan en vraag na wie haar voorstelde. Gaat het om een
nieuwe superuser, bel die persoon dan zelf, voordat u goedkeurt. Het scherm
laat zien of die persoon het e-mailadres heeft bevestigd. Is dat niet zo, dan kan iemand anders het
wachtwoord kennen.

## Als het te lang duurt

Een wijziging die niet op tijd is goedgekeurd of uitgevoerd, vervalt. Standaard
is dat 7 dagen om goed te keuren, en daarna nog 7 dagen om uit te voeren. Wat ze inhield, wordt dan verwijderd. De auditlog bewaart dat ze er was, wie haar voorstelde en wie
haar goedkeurde.

Komt het bericht bij niemand aan, dan begint de wachttijd niet. Voeg dan een ontvanger toe die wel
bereikbaar is, bijvoorbeeld in Webex; dat wacht niet. Of vraag de beheerder van de server om de
mailserver te herstellen (runbook).

<!-- field: passphrase -->
## Wachtwoordzin

De wachtwoordzin van een export of een document wordt niet bewaard terwijl de wijziging wacht. U vult haar
bij **Uitvoeren** opnieuw in.

<!-- field: passphrase_repeat -->
## Wachtwoordzin herhalen

Dezelfde wachtwoordzin nog een keer, zodat een typefout de export niet onleesbaar maakt.
