# Koppelingen van de organisatie

Op dit scherm legt de superuser elke koppeling van een organisatie met een ander platform vast: de
mailserver (SMTP) voor e-mail, de sms-gateway voor sms, de eigen Webex-verbinding, het eigen
contactcenter en de meldingen aan het team. U opent het via **Organisaties → organisatie → Overzicht → Koppelingen**; het oude adres
van het scherm **Kanalen** leidt hierheen. Wachtwoorden en API-sleutels zijn alleen te schrijven:
een opgeslagen geheim staat als **Ingesteld** op het scherm, met een uitklapper **Vervangen** die het invoerveld opent; een geheim dat nog ontbreekt toont **Niet ingesteld** en het veld meteen (ADR 0022, ADR 0135). Een
wachtwoord wordt opgeslagen precies zoals u het typt, met spaties aan het begin of eind. Een
API-sleutel gaat in een HTTP-header mee: alleen de letters A–Z, cijfers en leestekens, zonder spatie
aan het begin of eind; het scherm weigert een andere sleutel met een melding bij het veld. De
koppelingen van de installatie zelf (de Service App van Webex) staan op **Platform → Koppelingen**
([uitleg](integrations.md)).

Elke kaart zegt met een woord hoe het met haar koppeling staat, met dezelfde woorden als het
overzicht op **Platform → Koppelingen**: **Eigen verbinding**, **Onvolledig**, **Via de installatie
(standaard)** (Webex en e-mail via de Service App of de mailserver van de installatie, die blijven),
**Via de installatie (tijdelijk)** (het contactcenter, dat een volgende versie niet meer van de
installatie leent) of **Niet gebruikt**. De kaart van de Webex-bot zegt alleen of er een token is.

## Alleen lezen voor de beheerder van de organisatie

De beheerder van een organisatie opent hetzelfde scherm en ziet dan een overzicht, geen
formulieren (ADR 0131, punt O2; besloten op 2026-12-20). Per dienst staan de stand, geschreven als
woorden en niet alleen als kleur, en wat de dienst gebruikt:

- **Eigen verbinding**: de organisatie heeft de koppeling zelf ingericht en ze is compleet;
- **Onvolledig**: er is iets opgeslagen, maar er ontbreekt een gegeven;
- **Via de installatie (standaard)** of **(tijdelijk)**: de organisatie heeft geen eigen koppeling
  en gebruikt wat de installatie biedt. Wat dat is, staat hier niet;
- **Niet gebruikt**: er is geen eigen koppeling en ook geen standaard.

Bij Webex en het contactcenter staan de diensten die de koppeling gebruiken, met een verwijzing
naar hun instellingen. Het overzicht toont geen geheimen, geen adressen, geen resultaat van een
controle en niets van andere organisaties of van de installatie. Een koppeling inrichten,
wijzigen, controleren of testen blijft aan de superuser.

## Zo test u de koppelingen

Bovenaan het scherm staat de volgorde waarin u test; elke stap linkt naar de kaart die hem doet.
Werk van boven naar beneden:

1. **Webex**: sla de Service App van de organisatie op en kies **Verbinding controleren**.
2. **Webhooks**: kies **Webhooks registreren** en daarna **Registraties controleren**.
3. **Aflevering**: kies **Aflevering testen**. Een ondertekende testgebeurtenis moet aankomen op
   de eigen adressen van de organisatie.
4. **Contactcenter**: sla de verbinding op. OpenPlanner meldt het webhookadres zelf aan bij het
   contactcenter; lukt dat niet, dan staat dat op de kaart.
5. **E-mail**: sla de mailserver op, verstuur een testmail en controleer het afzenderdomein.
6. **Sms**: sla de gegevens van de sms-dienst op.
7. **Meldingen aan het team**: voeg een e-mailadres of Webex-ruimte toe en verstuur een
   testmelding.
8. **Per groep**: open de groep vanaf het overzicht van de organisatie en kies **Koppeling
   controleren** op de instellingen van de groep. Die controle maakt een proefvergadering en een
   proeftaak van begin tot eind, via de verbindingen die de afspraken van de groep gebruiken: die
   van de organisatie als die er is, anders die van de installatie. Gebruikt de groep de eigen
   verbinding van de organisatie, dan controleert zij ook de webhooks op de eigen adressen van de
   organisatie.

## E-mail

Vul de mailserver van de organisatie in: host, poort, beveiliging (STARTTLS op 587, TLS op 465)
en, als de server dat vraagt, een gebruikersnaam met wachtwoord. Een login zonder STARTTLS of
TLS weigert het portaal: het wachtwoord zou dan leesbaar over de lijn gaan. In productie weigert het portaal
ook een server zonder STARTTLS of TLS (*geen*): de e-mail bevat namen, adressen en deelnamelinks.
Alleen de beheerder van de server kan een uitzondering toestaan, met de hostinstelling
`SMTP_PLAINTEXT_RELAY_ALLOWED`; een oudere server van die soort staat als fout op het overzicht en wordt
niet meer gebruikt om te verzenden: de e-mail gaat niet weg en de testmail zegt waarom. Zet de
server op STARTTLS of TLS.

Het **afzenderadres** is wat deelnemers in hun postvak zien. Gebruik een adres van het domein van
de organisatie, bijvoorbeeld `afspraken@acme.nl`, met een **afzendernaam** zoals
"Acme Demo, afspraken". Het **antwoordadres** is waar een antwoord van een deelnemer
terechtkomt; laat het leeg als het afzenderadres zelf bemenst is. De **DKIM-selector** is
alleen nodig voor de controle hieronder; vraag hem aan uw mailbeheerder.

Zonder eigen instellingen gaat de e-mail van de organisatie via de mailserver van de
installatie, als de serverbeheerder die heeft ingesteld.

## Testmail

Een testmail gaat door precies de server die het systeem voor deze organisatie gebruikt. Slaagt
hij, dan accepteert de server de mail; dat zegt nog niets over het postvak van de deelnemer. Mislukt
hij, dan staat erbij waarom, in eigen woorden en zonder het antwoord van de server.

## Afzenderdomein

Of een e-mail in het postvak of in de spammap belandt, beslissen ontvangers (Gmail, Outlook, de
Nederlandse providers) vooral op de DNS-records van het domein in het afzenderadres. De knop
**Afzenderdomein controleren** leest die records en geeft per record een oordeel:

| Record | Wat het is | In orde als |
|---|---|---|
| SPF | Welke servers namens het domein mogen mailen | Er is één record dat eindigt op `-all` of `~all` |
| DKIM | De handtekening die de mailserver op elke mail zet, met de publieke sleutel in DNS | De sleutel van de ingevulde selector is gevonden |
| DMARC | Wat een ontvanger doet als SPF en DKIM niet kloppen, en waar hij dat meldt | Het beleid is `quarantine` of `reject` |

De oordelen betekenen:

- **In orde**: het record is er en is goed opgebouwd.
- **Aandachtspunt**: het record is er, maar beschermt niet. Bij SPF eindigt het op `+all` of
  `?all`; bij DMARC staat het beleid op `none` (alleen rapporteren).
- **Ontbreekt** of **Ongeldig**: laat uw mailbeheerder het record toevoegen of nakijken.
- **Niet vast te stellen**: de DNS-opzoeking is mislukt. Probeer het later opnieuw; blijft het
  zo, waarschuw dan de serverbeheerder.
- **Niet gecontroleerd**: alleen bij DKIM, zolang de selector niet is ingevuld.

Voor Nederlandse organisatiedomeinen zijn SPF, DKIM en DMARC met `p=reject` verplicht (Forum
Standaardisatie, "pas toe of leg uit"). De onafhankelijke test daarvoor is **internet.nl**;
gebruik die als sluitstuk.

### De automatische herhaalcontrole

U hoeft de knop niet te onthouden. De worker controleert elk afzenderdomein dat in gebruik is
(de afzenders van alle organisaties en de terugvalafzender van het platform) met het interval
dat de superuser instelt (standaard elke 24 uur). Wordt een record slechter, bijvoorbeeld
doordat het DMARC-record is verdwenen, dan ziet de superuser een systeemgebeurtenis
`mail.domain_check` met het domein en het record, en nogmaals zodra het domein weer in orde is.
Een opzoeking die mislukt verandert niets, dus een DNS-storing geeft geen alarm. De eerste keer
dat een domein wordt bekeken wordt het alleen vastgelegd. Draai **Afzenderdomein controleren**
voor de details.

### Wat de controle niet ziet

De controle leest alleen DNS. Zij ziet niet of uw mailserver de mail ook echt ondertekent, en
met welk domein. Dat is de valkuil: DMARC slaagt alleen als het domein waarmee de server
ondertekent (of het domein dat SPF controleert) gelijk is aan het domein van het
afzenderadres. Verstuurt u `afspraken@acme.nl` via een provider die ondertekent voor
`provider.example`, dan belandt de mail in spam, hoe goed de records ook zijn. Vraag uw
mailbeheerder dus om twee dingen: dat de server met het domein van het afzenderadres
ondertekent, en welke selector hij daarvoor gebruikt.

Verder helpt: een vaste afzender per organisatie (niet wisselen), korte en voorspelbare
onderwerpregels, en bij problemen de DMARC-rapporten laten uitlezen door de mailbeheerder.

## Sms

Kies de provider, vul de API-host en de API-sleutel in, en de afzender die deelnemers zien: een
naam van ten hoogste elf tekens of een geregistreerd nummer. De landcode geldt voor nummers die
zonder landcode zijn ingevuld.

## Webex

Alleen de superuser stelt dit in. Een organisatie met een eigen Webex-organisatie keurt daar een
Service App goed; deze kaart bewaart die (ADR 0131). Vul de **Client ID** van de Service App in,
de **Client secret** en het **Refresh token** dat de beheerder van de Webex-organisatie kreeg toen
die de Service App goedkeurde. De **Webex API-host** is alleen nodig voor een andere host dan de
openbare: alleen `https://` met een hostnaam, zonder pad; een host op deze server of in een intern
netwerk weigert het portaal. Een nieuwe verbinding vraagt beide geheimen. De geheimen worden
versleuteld bewaard en nooit meer getoond; de uitklapper **Vervangen** opent het veld voor een nieuw geheim, en wie niets invult, laat het opgeslagen geheim staan. Wijzigt
u de client ID of de host, dan is dat een andere Service App: vul dan beide geheimen opnieuw in.
Het portaal stuurt de bewaarde geheimen nooit naar een andere Service App of host.

De kaart zegt met een woord welke verbinding de organisatie gebruikt:

- **Eigen verbinding**: de Service App is compleet opgeslagen.
- **Onvolledig**: de client secret of het refresh token ontbreekt; de controle draait dan niet, en
  het contactcenter meldt zich nog met zijn eigen gegevens aan.
- **Via de installatie (standaard)**: geen eigen verbinding; de organisatie gebruikt de Service
  App van de installatie. Een eigen verbinding vervangt die voor deze organisatie.
- **Niet gebruikt**: geen eigen verbinding en geen Service App van de installatie.

Onder **Wat deze verbinding gebruikt** staat wat er nu mee werkt. Het contactcenter van de soort
Webex Contact Center meldt zich met deze verbinding aan zodra die compleet is: de kaart van het
contactcenter vraagt dan geen eigen client ID en geheimen meer. Ook de vergaderingen van de
groepen van de organisatie gaan via deze verbinding zodra die compleet is: de proefvergadering,
de vergadering van een afspraak en het ingebedde gesprek. De kaart noemt dan elke groep met een
Webex-host, met een link naar haar instellingen. Tot de verbinding compleet is, gaan de
vergaderingen via de Service App van de installatie.

Een vergadering blijft bij de verbinding die haar maakte. Verplaatsen, annuleren, de status van
het gesprek en de gast van het ingebedde gesprek gaan via die verbinding, ook als de organisatie
daarna een eigen verbinding opslaat of verwijdert. Alleen nieuwe vergaderingen gaan via de
verbinding van nu. Staan er nog komende vergaderingen die de andere verbinding maakte, dan
noemt de kaart hoeveel. Een nieuwe client ID of host in een andere Webex-organisatie kan de
vergaderingen van de vorige Service App niet bereiken; wissel daarom alleen als er geen komende
vergaderingen meer zijn.

**Verbinding controleren** doet de controles van `wxcc-check` met de tokens van deze
organisatie: een token ophalen, en elke soort aanroep die OpenPlanner doet, zonder iets te
veranderen. Meldt het contactcenter zich met deze verbinding aan, dan worden ook de aanroepen
naar Webex Contact Center gecontroleerd. De uitkomst blijft op de kaart staan met per aanroep
een oordeel en een hint, zoals op **Platform → Koppelingen**.

**Webex-verbinding verwijderen** wist de verbinding, haar tokens en de laatste controle. Een
contactcenter dat zich ermee aanmeldde, gebruikt daarna weer zijn eigen client ID en geheimen,
als die er nog zijn. Nieuwe vergaderingen gaan via de Service App van de installatie; een
vergadering die deze verbinding maakte, en de gast van het ingebedde gesprek, kan OpenPlanner
daarna niet meer verwijderen of bijwerken. Verwijder de verbinding dus pas als er geen komende vergaderingen meer van zijn, of
ruim die vergaderingen zelf op in Webex. Haar webhooks blijven bij Webex staan en wijzen naar het
adres van de organisatie, dat ze niet meer aanneemt: laat het hostteam `webhooks-reset
--organisation` draaien voordat u haar verwijdert, of laat de Webex-beheerder ze daarna
verwijderen. Een andere client ID of host wist ook de tokens en de laatste controle.

Had een organisatie al een eigen Webex Contact Center met een Service App, dan zet OpenPlanner
die bij het starten van deze versie eenmalig over naar deze kaart, met de tokens die al waren
uitgegeven. Het auditlog noemt dat *Koppeling overgezet naar de Webex-verbinding*. Het
contactcenter houdt in deze versie zijn eigen kopie. Dat gebeurt één keer: een verbinding die u
daarna verwijdert, komt bij een herstart niet terug.

### Webhooks

Webex meldt het begin en einde van de vergaderingen van deze organisatie op een eigen adres,
`/webhooks/webex/{organisatie}`, dat op de kaart staat. Het adres heeft een eigen geheim dat
OpenPlanner maakt bij het opslaan van de verbinding; niemand typt of ziet het. Op dat adres zoekt
OpenPlanner alleen vergaderingen op die deze verbinding voor een afspraak van deze organisatie
heeft gemaakt. Een vergadering van de installatie of van een andere organisatie is daar onbekend.

- **Webhooks registreren** registreert per hostaccount van de groepen met video één set webhooks bij
  Webex, op het eigen adres, of werkt die bij. Heeft de organisatie een Webex Contact Center, dan
  wordt ook het abonnement van het contactcenter vernieuwd: het nieuwe wordt gemaakt voordat het
  oude op hetzelfde adres verdwijnt, zoals bij **Opslaan**. Er wordt geen webhook verwijderd en geen
  registratie op een ander adres aangeraakt, ook niet als organisaties dezelfde Webex-organisatie
  delen. Bestaande webhooks krijgen daarbij het huidige geheim. Registreer opnieuw nadat u een host
  aan een groep hebt toegevoegd of gewijzigd, en nadat u een andere Service App of API-host hebt
  opgeslagen: die krijgt een nieuw geheim, en de webhooks van daarvoor worden pas daarmee
  bijgewerkt.
- **Nieuw webhookgeheim maken** vervangt het geheim en geeft het meteen aan de bestaande webhooks.
  Het vorige geheim blijft werken tijdens de overlap die de platformbeheerder instelde
  (standaard 60 minuten); de kaart zegt tot wanneer.
- **Bezorgingen pauzeren** laat het adres ondertekende bezorgingen beantwoorden zonder ze te
  verwerken, zoals bij het contactcenter. Webex houdt zijn webhooks.
- **Registraties controleren** toont wat er bij Webex op de eigen adressen staat: actueel,
  ontbrekend of verouderd. Een registratie op het adres van een andere organisatie of van de
  installatie staat er met het volledige adres bij en blijft ongemoeid.
- **Aflevering testen** stuurt naar elk eigen adres een ondertekende en een verkeerd ondertekende
  testgebeurtenis. De ondertekende moet aankomen en telt als test, nooit als onbekend werk; de
  andere moet worden geweigerd. Geen van beide wijzigt een afspraak of geeft een melding. Heeft de
  verbinding een lijst van bronnetwerken, dan staat het eigen adres van deze server daar niet op
  en meldt de test dat het netwerk is geweigerd: de lijst bevat de netwerken van het platform. Een afgeleverd ondertekend
  testbericht toont het adres waarvan de applicatie de aanroep zag komen.

Een verouderde registratie ruimt de beheerder van de host op met
`webhooks-reset --organisation {organisatie}` (eerst zonder `--yes`, dan zien ze wat er weg zou
gaan). Dat verwijdert alleen verouderde registraties op de eigen adressen van deze organisatie.

## Contactcenter

Alleen de superuser stelt dit in. Een organisatie kan haar eigen contactcenter koppelen, ook als
dat een andere omgeving (tenant) is dan die van de installatie. Kies het **Platform**, vul het
**API-adres** van uw regio in (alleen https), de **Client-ID** van de Service App en het
**Clientgeheim**. Het **Refresh-token** is het token dat de Service App kreeg toen de beheerder
van uw omgeving haar toestemming gaf. De geheimen worden versleuteld bewaard en nooit meer
getoond; **Vervangen** opent het veld voor een nieuw geheim, en zonder invoer blijft het bewaarde geheim staan.

Na het opslaan ziet u het **Webhookadres** van deze organisatie. Het contactcenter meldt daar de
status van taken. OpenPlanner controleert elke melding met een geheim dat de server zelf maakt;
niemand typt of ziet het. Met **Nieuw webhookgeheim maken** vervangt u het, bijvoorbeeld als u
denkt dat het is uitgelekt. Het contactcenter krijgt het nieuwe geheim direct te horen. Het oude
geheim blijft nog even werken (de platformbeheerder stelt in hoe lang, standaard 60 minuten), zodat
er geen melding verloren gaat terwijl het contactcenter het nieuwe overneemt; de kaart zegt tot
wanneer. Maakt u meteen daarna nog een nieuw geheim, dan werken de oude direct niet meer: zo beëindigt u een
uitgelekt geheim zonder te wachten (de platformbeheerder kan die tijd ook op 0 zetten). *Geziene
bezorgingen* telt hoeveel meldingen nog met het oude geheim zijn gecontroleerd: blijft dat op nul, dan
gebruikt het contactcenter het nieuwe. Zegt de kaart dat het contactcenter het nieuwe geheim niet
heeft gekregen, of dat er nu geen abonnement is, dan probeert er niets vanzelf opnieuw: controleer de
rechten van de Service App en druk op **Opslaan** op de kaart om opnieuw aan te melden. **Eigen koppeling verwijderen**
wist de koppeling en haar geheimen.

Zolang een organisatie geen eigen koppeling heeft, gebruikt zij de koppeling van de installatie.
Die terugval verdwijnt in een volgende versie. Met een eigen koppeling gaan de taken van deze
organisatie alleen via die koppeling; ontbreekt het clientgeheim of het refresh-token, dan wachten
ze tot de koppeling compleet is. Een API-adres op deze server of in een intern netwerk wordt
geweigerd. Bij het opslaan meldt OpenPlanner het webhookadres met het geheim aan bij het contactcenter,
en opnieuw na **Nieuw webhookgeheim maken**. Lukt dat niet, dan zegt de melding bovenaan het
scherm dat; controleer de rechten van de Service App (cjp:config_write) en maak daarna een
nieuw webhookgeheim. Koppel of ontkoppel een organisatie als er geen taken open staan:
een taak die via de vorige koppeling is gemaakt, wordt niet meer via de nieuwe afgesloten.

### Bezorgingen pauzeren

Gebruik de knop **Bezorgingen pauzeren** op de kaart om het webhookadres van deze organisatie te
**pauzeren**, bijvoorbeeld terwijl u de flows van het platform wijzigt. Het is een knop op zich,
geen veld van het formulier hierboven; **Bezorgingen hervatten** zet het terug. Een gepauzeerd adres
controleert elke aanroep nog net als voorheen (netwerk, handtekening, tijd): een aanroep die
geweigerd zou worden, wordt geweigerd. Een aanroep die klopt krijgt het gebruikelijke `204`, zodat
het platform zijn aanmelding houdt en die niet uitzet, maar de gebeurtenis wordt weggegooid: er
wordt niets bij de boeking vastgelegd en niets onthouden, dus de herbezorging door het platform
nadat u hervat is, wordt wel verwerkt. De kaart toont een melding *Gepauzeerd* zolang het duurt en
telt de gebeurtenissen die zijn weggegooid, en de statusschermen (*Koppelingen* en de statuskaart
op het overzicht) tonen het adres als gepauzeerd: de *laatste gebeurtenis* daar staat stil, en dat
is geen gezonde en ook geen rustige koppeling. Pauzeren of hervatten verandert het
webhookgeheim en de aanmelding bij het platform niet.

Hervatten speelt wat is weggegooid niet opnieuw af. De toestanden van de open taken worden
bijgewerkt door de periodieke controle van de taken (die op een schema draait en niet vanaf de kaart
te starten is), dus een toestand kan even duren voor hij is ingehaald.

<!-- field: cc_allowed_networks -->
### Toegestane bronnetwerken

De netwerken waarvandaan de webhooks van het contactcenter naar het adres van deze organisatie
mogen komen, één per regel in CIDR-notatie (bijvoorbeeld `203.0.113.0/24`; een enkel adres mag ook),
hooguit 32. Vraag de leverancier van het contactcenter om zijn actuele reeksen. De lijst **vervangt**
voor deze koppeling de standaardlijst van de installatie; leeg betekent dat de standaardlijst van de
installatie geldt, en zonder standaardlijst mag elke bron aanroepen.

De kaart zegt altijd in welke van drie standen het adres staat: *niet beperkt* (elke bron mag
aanroepen; de handtekening beslist nog steeds), *beperkt tot N netwerken* (uit de eigen lijst van
deze koppeling of de standaardlijst van de installatie) of *een lijst is verplicht en ontbreekt* (de
host eist een lijst, dus het adres accepteert geen enkele aanroep tot er een is). Een lijst is een
extra laag, niet het slot: de reeksen van de leverancier worden door al zijn klanten gedeeld, dus
elke aanroep uit de lijst moet nog steeds een juiste handtekening dragen, en een verouderde lijst
weigert de leverancier zelf. Houd de lijst bij als de leverancier nieuwe reeksen aankondigt.

Een lijst kan alleen worden beoordeeld zolang de proxy voor OpenPlanner het adres van de aanroeper
goed doorgeeft. Als het proxyvertrouwen `FORWARDED_ALLOW_IPS` `*` is of breder dan één host, zegt de
kaart dat in rood en worden aanroepen naar dit adres geweigerd tot de host het herstelt. Een
enkele aanroep waarvan het adres niet te vertrouwen is (doorgestuurde headers die zijn peer niet
mocht sturen) wordt op zichzelf geweigerd; het herstel
staat in het runbook, *Webhooks refused for their network*. Alleen de lijst opslaan verandert het
webhookgeheim en de aanmelding bij het platform niet.

Drie opstellingen kunnen geen lijst gebruiken: een proxy die door een heel netwerk wordt vertrouwd
in plaats van door één adres (een Kubernetes-ingress, waarvan de pods wisselen), een content
delivery network vóór de proxy (de aanroeper wordt het adres daarvan, en dat in de lijst zetten laat
al zijn klanten toe) en een leverancier die een publieke naam vanaf een privéadres aanroept. Laat de
lijst dan leeg en vertrouw op de handtekening, of vraag het aan uw platformbeheerder.

Een netwerk dat een hele adresfamilie dekt (`0.0.0.0/0` of `::/0`, of een IPv6-netwerk als `::/1`
dat ook elk als IPv6 geschreven IPv4-adres bevat) wordt geweigerd: dat is geen lijst. Is de opgeslagen lijst niet te lezen, dan zegt de kaart dat en accepteert het adres geen
enkele aanroep tot u de lijst opnieuw opslaat.

**Stuur nadat u een lijst hebt ingesteld een testbezorging** en controleer op de kaart, onder
*Geziene bezorgingen*, dat die wordt geaccepteerd. Een lijst die de leverancier buiten sluit, ziet u
daar als een weigering vanwege het netwerk.

### Geziene bezorgingen

Onder de pauze toont de kaart wat OpenPlanner op dit adres zag: *Laatst geaccepteerd*, *Laatst
geweigerd* met de reden in woorden, het aantal aanroepen in het huidige venster per uitkomst
(geaccepteerd, geaccepteerd maar al eerder gezien, gecontroleerd en weggegooid tijdens de pauze,
gecontroleerd maar over werk dat deze koppeling niet heeft aangemaakt, en elke reden van een
weigering), de fouten bij afzonderlijke aanroepen waarvan het bronadres niet te vertrouwen was, per
soort, en hoeveel weigeringen van binnen uw eigen netwerklijst kwamen. Zo ziet u of de leverancier
doorkomt en waarom een aanroep werd geweigerd.

Deze aantallen zijn van het draaiende webproces sinds het venster begon (het venster voor
beveiligingsgebeurtenissen, een instelling van de platformbeheerder). Een herstart maakt ze leeg en
elk proces telt voor zichzelf, dus een rustige kaart na een herstart zegt niets. De laatste tijden
blijven staan zolang het proces draait.

Er zijn twee meldingen, elk hooguit eenmaal per venster, zodat de een de ander niet kan
verbergen. Gebeurt het volgende op dit adres binnen het venster vaker dan het *waarschuwingsaantal
voor weigeringen* van het platform (standaard 20), dan meldt één systeemgebeurtenis het. Groep
*signed*: een bezorging die wel getekend was maar te oud is, een weigering van een aanroep van
binnen uw eigen netwerklijst, of een gebeurtenis over werk dat deze koppeling niet heeft
aangemaakt (de aanmelding wijst mogelijk naar het verkeerde adres); een vreemde kan dit niet
alleen veroorzaken (is uw lijst een bereik dat de leverancier met anderen deelt, dan kan ook een aanroeper binnen dat bereik die niet de leverancier is deze melding veroorzaken; de handtekening weigert hem nog steeds). Groep *list*: weigeringen vanwege het netwerk nadat een bezorging was
geaccepteerd, wat betekent dat uw lijst verouderd kan zijn. Een vreemde die het adres kent kan
de *list*-melding ook veroorzaken terwijl echte bezorgingen binnenkomen: het kost één
gebeurtenis per venster en verbergt niets. Andere mislukte aanroepen van vreemden staan op de
kaart en geven geen melding.

### Chatberichten

Voor een dienst waarvan de deelnemer een chat naast het gesprek krijgt, bezorgt het contactcenter de
berichten van het gesprek op een tweede adres op de kaart, **Chatberichten**, dat eindigt op
`/messages`. Dat adres heeft een eigen geheim, los van het webhookgeheim.

1. Kies **Geheim voor dit adres maken**. De volgende pagina toont het adres en het geheim
   **één keer**; OpenPlanner bewaart het geheim versleuteld en kan het niet opnieuw tonen.
2. Zet in de console van het contactcenter het adres als webhookadres van het berichtenkanaal en het
   geheim als geheim ervan.
3. Kwijt? Maak een nieuw geheim. Het geheim dat tot dan werkte, blijft nog werken tijdens de overlap
   die de platformbeheerder instelde (standaard 60 minuten), zodat er geen bericht verloren gaat terwijl u het
   nieuwe plakt; de kaart zegt tot wanneer.

Zolang er geen geheim is gemaakt bestaat het adres niet en wordt elke aanroep beantwoord als een
onbekend adres. De pauze en de toegestane bronnetwerken van de kaart gelden ook voor dit adres. Is het
adres niet bereikbaar, dan mislukt de flow van het contactcenter bij de eerste berichtstap en eindigt de
taak voordat een medewerker hem ziet.

De berichten van de medewerker worden bij de afspraak bewaard en samen met die afspraak verwijderd,
hoogstens 24 uur na de afspraak, net als de gegevens van de deelnemer. Het contactcenter bewaart een eigen
gespreksverslag; de verwijdering door OpenPlanner bereikt dat niet. De chat van de vergadering zelf staat
voor deze diensten uit, dus medewerkers antwoorden alleen in het bureaublad van het contactcenter.

### Inrichting

Met een eigen koppeling toont de kaart de link **Inrichting bekijken**. Die pagina zet naast elkaar
wat de groepen van deze organisatie in het contactcenter nodig hebben en wat er al staat: skills,
multimediaprofiel, site, teams, wachtrijen, kanalen, assets, flows en entry points. Bij openen toont de
pagina alleen wat nodig is. **Vergelijken met het contactcenter** leest het contactcenter, met de
eigen Service App van de organisatie, en toont per object of het er staat. Vergelijken maakt,
wijzigt en verwijdert niets; **Toepassen** (hieronder) maakt wat ontbreekt en **Verwijderen** haalt weg wat OpenPlanner maakte.

Wat OpenPlanner nodig vindt, volgt uit de eigen gegevens:

- een skill per skill van de organisatie die een contactcentercode heeft;
- een team en een wachtrij per groep die afspraken naar het contactcenter doorzet (een work
  item-wachtrij, of voor een gesprek een wachtrij voor custom messaging);
- een kanaal per soort taak: het kanaal dat de groep noemt, anders een kanaal met de prefix;
- een asset en een entry point per kanaal en business address;
- een flow per soort taak: de flow van OpenPlanner, met een tak per groep naar haar wachtrij,
  tenzij de groep bij haar contactcentervelden in *Eigen WxCC-flow* een eigen flow noemt.

Elke naam begint met de **prefix**. U kiest die op de kaart, onder **Prefix**: 2 tot 20 tekens,
alleen hoofdletters A-Z, cijfers en `_` (geen `-`). Zonder keuze is het de korte naam van de
organisatie in hoofdletters, zonder `-` (`acme-demo` wordt `ACMEDEMO`). Een prefix die gelijk is aan
die van een andere organisatie, die met `_` voortzet (`ACME_2` naast `ACME`) of door die met `_`
wordt voortgezet, wordt geweigerd: anders zou OpenPlanner objecten van de ander voor eigen houden.
Zodra **Toepassen** een object heeft gemaakt, ligt de prefix vast; de kaart toont hem dan zonder
formulier. Een kanaal dat een groep zelf noemt, houdt die naam; de pagina markeert het als *Naam
uit de groep, zonder prefix*. Een flow die een groep noemt, markeert de pagina als *Eigen flow van
de groep*: OpenPlanner leest die op naam en maakt, importeert of wijzigt hem nooit.

Per object staat er een van vijf woorden:

- **Aanwezig**: het contactcenter heeft een object dat ermee overeenkomt. Een asset telt als
  aanwezig als er een asset is op het kanaal van de groep met het business address van de groep,
  hoe die ook heet; een entry point als er een entry point is voor die asset. Wat u met de hand
  inrichtte, telt dus mee.
- **Ontbreekt**: er is niets dat ermee overeenkomt en de naam is vrij.
- **In de weg**: de naam is bezet door iets anders, of het object heeft het verkeerde type
  (bijvoorbeeld een kanaal dat geen work item-kanaal is).
- **Onbekend**: het contactcenter gaf dit deel niet vrij. Nodig zijn `cjp:config_read` en de
  beheerrol voor Contact Center.
- **Verouderd**: de flow van OpenPlanner staat er, maar gemaakt voor minder groepen of door een
  eerdere release. Toepassen vervangt hem nog niet en maakt er geen nieuw entry point op; geef een
  groep zonder tak die tak en haar entry point met de hand in Control Hub.

Een groep zonder business address heeft nog geen asset nodig: het adres kiest u zelf, op de groep.

#### Toepassen

Na een vergelijking zonder fout en zonder **Onbekend** toont de pagina **Toepassen**, als deze
installatie dat toestaat. Het beheer van de host zet dat aan met
`CONTACT_CENTER_PROVISIONING_WRITE`; staat die uit, dan zegt de pagina dat en vergelijkt ze alleen.
De Service App heeft dan naast `cjp:config_read` ook `cjp:config_write` nodig; zonder die scope
weigert het contactcenter het eerste object en staat de reden in het resultaat.

Toepassen maakt elk object dat **Ontbreekt** en de prefix draagt, in de volgorde van de pagina:
skills, multimediaprofiel, site, teams, wachtrijen, kanalen, assets, flows en entry points. Het
wijzigt en verwijdert niets dat er staat, en raakt een object **In de weg**, een naam uit de groep
of een eigen flow van een groep niet aan. De flow van OpenPlanner wordt in Flow Designer van de
organisatie geïmporteerd en gepubliceerd; een entry point start de flow van zijn groepen, dus
groepen met hetzelfde business address kiezen dezelfde flow. De waarden die een object meekrijgt, staan onder
*Overzicht › Instellingen › Contactcenter inrichten*: de servicedrempel en de langste wachttijd van
een wachtrij, en hoeveel werkitems en gesprekken een medewerker tegelijk behandelt. Een wachtrij
van een groep met een dienst die vaardigheden met een contactcentercode vraagt, verdeelt op skills;
de andere naar de medewerker die het langst beschikbaar is. Een gemaakt kanaal komt in het lege
veld *Kanaal* van zijn groepen. Een asset voor gesprekken krijgt het berichtenadres en het geheim
daarvan mee; maak dat geheim eerst op deze kaart.

Toepassen werkt op het plan dat u zag. Is het contactcenter of zijn de groepen sindsdien veranderd,
dan maakt het niets en toont het het nieuwe plan. Weigert het contactcenter een object, dan stopt
het: wat al gemaakt is blijft vastgelegd, de reden van het contactcenter staat in het resultaat, en
een object dat naar iets ontbrekends verwijst, wordt overgeslagen. Elk gemaakt of geweigerd object
komt in het auditlog, met soort, naam en de id van het contactcenter. Een verlopen token vernieuwt
OpenPlanner zelf, eenmaal per aanvraag.

#### Verwijderen

Heeft OpenPlanner hier iets gemaakt, dan toont de pagina **Verwijderen**, als deze installatie
schrijft (`CONTACT_CENTER_PROVISIONING_WRITE`). Typ de prefix en kies **Verwijderen**: OpenPlanner
haalt dan weg wat het met **Toepassen** maakte en vastlegde, het laatst gemaakte eerst, dus entry
points, flows, assets, kanalen, wachtrijen, teams, site, multimediaprofiel en skills. Een andere
prefix verwijdert niets.

Een object wordt gevonden op de id van het contactcenter, niet op de naam. Wat iemand anders
maakte, ook met de prefix, blijft staan. Heeft een object inmiddels een naam zonder de prefix,
dan blijft het ook staan (*Blijft staan*) en blijft het vastgelegd; geeft u het de naam terug,
dan verwijdert een volgende keer het wel. Is een object al weg, dan vergeet OpenPlanner alleen
de vastlegging (*Was al weg*).

Een flow wordt eerst geëxporteerd. Het resultaat biedt elke geëxporteerde flow als download aan
(JSON); bewaar die meteen, want OpenPlanner bewaart de export niet. Met Flow Designer importeert u
een flow weer. Kan een flow niet worden geëxporteerd, dan wordt hij niet verwijderd.

Weigert het contactcenter een object, bijvoorbeeld een team dat een wachtrij van iemand anders nog
gebruikt, dan stopt Verwijderen: wat erna kwam, is niet geprobeerd en blijft vastgelegd, en de reden
staat in het resultaat. Elk verwijderd, al verdwenen of geweigerd object komt in het auditlog, met
soort, naam en de id van het contactcenter. Is niets meer vastgelegd, dan kunt u de prefix op de
kaart weer kiezen. Gebruikers en hun toewijzingen raakt Verwijderen nooit.

## Wat wordt vastgelegd

Elke wijziging komt in het auditlog met de namen van de gewijzigde velden, nooit de waarden.
Van een testmail staat het resultaat in het log, niet het adres; van een domeincontrole het
oordeel, niet de records.

## Meldingen aan beheerders

**Opnieuw inloggen.** Dit is nodig voor een wijziging bij de meldingen. U moet kort geleden zelf
uw wachtwoord of tweede factor hebben ingevoerd, ook als u al in het portaal werkt. Zo kan iemand
met een gestolen sessie dit niet doen. U gaat eerst naar het inlogscherm, of de pagina toont
**Opnieuw inloggen**: gebruik dat voordat u het formulier invult. De login telt daarna 60 minuten,
tenzij de superuser een kortere tijd koos.
Heeft uw installatie gekozen wie zulke wijzigingen goedkeurt, dan wachten de meeste daarna op
[Goedkeuringen](approvals.md).

Waar OpenPlanner meldingen heen stuurt als er iets misgaat met de koppelingen van deze
organisatie of de taken van haar groepen: een e-mailadres van de beheerders of een Webex-ruimte.
Per adres kiest u **Vanaf**: alle waarschuwingen en storingen, of alleen storingen. Hoogstens tien
adressen. Met **Testmelding sturen** controleert u een adres meteen. De ontvanger opent de link in dat
bericht en kiest **Bevestigen**; de kolom **Bevestigd** toont tot wanneer dat geldt. Daarna vraagt
OpenPlanner het opnieuw. Ook een adres dat niet bevestigde, krijgt de meldingen.

Een melding die blijft, komt na het herhaalinterval opnieuw (instelling *Melding opnieuw sturen
na*, standaard vier uur); tussendoor telt OpenPlanner alleen, en het volgende bericht noemt hoe
vaak. Lukt het versturen niet, dan probeert OpenPlanner het na 1, 5 en 15 minuten opnieuw. Een
bericht bevat alleen codes, de organisatie, de groep, het tijdstip en een link naar het portaal:
nooit gegevens van deelnemers.

Bekijkt één medewerker binnen een uur van veel deelnemers de contactgegevens, dan is dat ook een
waarschuwing. Die komt alleen opnieuw als het opnieuw gebeurt. Neemt geen adres hier
waarschuwingen aan, of blijft het versturen mislukken, dan gaat ze naar de adressen van het hele
platform. Dat laatste geldt ook voor de melding dat een groep veel meer boekingen krijgt dan
gebruikelijk.

**E-mail** gaat via het mailkanaal hierboven (of het reservekanaal van het platform).

**Webex-ruimte**: maak in het Webex-ontwikkelaarsportaal een bot aan (alleen het recht
`spark:messages_write`), voeg de bot toe aan de ruimte, plak het token van de bot bij
**Webex-bot** en vul het id van de ruimte in als adres. Het token wordt versleuteld bewaard en
nooit meer getoond: er staat **Ingesteld**, en **Vervangen** opent het veld voor een nieuw token. Stap voor stap, met de terugval van een groep naar de eigen wachtrij: zie
[Contactcenter inrichten](contact-center-setup.md), stap 10 en 11.
