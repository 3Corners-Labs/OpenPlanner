# Authenticatie: identity providers van een organisatie

Op dit scherm ziet u met welke identity providers (inlogdiensten) de medewerkers van een
organisatie inloggen, en registreert de superuser er een. U opent het via **Organisaties →
organisatie → Overzicht → Authenticatie**. Organisatiebeheerders en auditors zien de status van
hun eigen organisatie; registreren, wijzigen, aan- en uitzetten en verwijderen is aan de
superuser en vraagt een recente login.

**Opnieuw inloggen.** Dit is nodig voor een wijziging op dit scherm. U moet kort geleden zelf uw
wachtwoord of tweede factor hebben ingevoerd, ook als u al in het portaal werkt. Zo kan iemand met
een gestolen sessie dit niet doen. U gaat eerst naar het inlogscherm, of de pagina toont **Opnieuw
inloggen**: gebruik dat voordat u het formulier invult. De login telt daarna 60 minuten, tenzij de
superuser een kortere tijd koos.
Heeft uw installatie gekozen wie zulke wijzigingen goedkeurt, dan wachten de meeste daarna op
[Goedkeuringen](approvals.md).

Zonder eigen provider loggen medewerkers in met een platformaccount. Een eigen provider geeft
alleen rechten binnen de eigen organisatie: een waarde die een andere organisatie of de
superuser noemt, wordt geweigerd (ADR 0083). Een organisatie kan er maximaal twee hebben,
zodat een overstap van de ene naar de andere zonder gat kan; de superuser kan dat maximum
bij **Geavanceerde instellingen** aanpassen.

## Stappenplan, waarschuwingen en een adres proberen

Bovenaan de pagina staat het **stappenplan**: de vijf stappen van de hostschakelaar tot een
geverifieerd domein, elk met zijn stand (*Klaar*, *Te doen* of *Wacht op een eerdere stap*).
Een **waarschuwing** staat erboven zodra een opzet nooit zal routeren, bijvoorbeeld een
provider die aan staat zonder geverifieerd domein, of een geverifieerd domein bij een provider
die uit staat.

Onder **Probeer een adres** vult u een e-mailadres of inlognaam in. De pagina zegt welke
provider het inlogscherm zou kiezen en waarom, met dezelfde regels als het echte inlogscherm.
Het adres wordt niet bewaard of gelogd en niet in een URL gezet; het antwoord noemt alleen het
domein. Hoort het domein bij een provider van een andere organisatie, dan staat er geen naam.

Het platformaccount blijft altijd bruikbaar: een adres op een ander domein, een inlognaam onder
het achtervoegsel van de ingebouwde provider, en de keuze **Inloggen met een platformaccount**
gaan naar de platformprovider.

## Een provider registreren

Registreer OpenPlanner eerst bij de provider, met de **redirect-URI** die op de pagina van de
provider staat en, bij een sleutelpaar, het **JWKS-adres**. Vul daarna het formulier in en
kies **Registreren**. Het discovery-document wordt meteen opgehaald en gecontroleerd: het adres
moet https zijn en openbaar bereikbaar, de issuer moet bij het adres horen en de provider moet
de code-flow met PKCE S256, een asymmetrische handtekening en de gekozen client-authenticatie
ondersteunen. Een afgewezen controle staat met de reden in het auditlog.

Een nieuwe provider staat uit. Doe eerst een **proeflogin**, zet hem dan aan.

<!-- field: key -->
### Sleutel

Kleine letters, cijfers en streepjes, uniek op de installatie en na registratie niet te
wijzigen. Elke identiteit die via deze provider inlogt begint ermee (`idp:<sleutel>:<sub>`),
zodat twee providers nooit dezelfde identiteit opleveren.

<!-- field: discovery_url -->
### Discovery-adres

Het adres van het OpenID Connect discovery-document, eindigend op
`/.well-known/openid-configuration`. Alleen https; een adres naar een intern netwerk of een
doorverwijzing wordt geweigerd.

<!-- field: client_auth -->
### Client-authenticatie

Standaard **sleutelpaar (private_key_jwt)**, zoals het NL GOV-profiel voorschrijft:
OpenPlanner maakt per provider een EC P-256 sleutelpaar, bewaart de privésleutel versleuteld
en publiceert de publieke sleutel op het JWKS-adres. De privésleutel wordt nooit getoond.
Kies **client secret** alleen als de provider geen private_key_jwt kan; het secret wordt
versleuteld opgeslagen en nooit meer getoond.

<!-- field: client_secret -->
### Client secret

Alleen bij client secret. Een opgeslagen secret toont **Ingesteld** en wordt nooit getoond; **Vervangen** opent het veld voor een nieuw secret. Zonder opgeslagen secret staat het veld open en staat er **Niet ingesteld**.

<!-- field: scopes -->
### Scopes

Gescheiden door spaties. `openid` is verplicht; `email` is nodig om bij een echte login het
domein van het adres te bevestigen.

<!-- field: entitlement_claim -->
### Entitlement-claim en -prefix

De claim in het ID-token met de rechten, en de prefix die elke waarde moet dragen. De
standaardwaarden zijn die van het platform; de waarden zelf staan op het scherm
**IdP-koppeling**.

## Proeflogin

**Proeflogin** stuurt u naar de provider. Na het inloggen ziet u welke claims terugkwamen (alleen
de namen), of `email_verified` waar was, het domein van het e-mailadres en welke rechten de
entitlement-waarden opleveren. Er wordt geen sessie gestart; uw eigen sessie blijft zoals
hij was. De uitslag staat in het auditlog als `idp.test_login`.

## Tweede factor (MFA-beleid)

Elke provider heeft een **MFA-beleid** (ADR 0100). De provider zelf vraagt om de tweede factor;
OpenPlanner controleert alleen dat het ID-token zegt dat die is gebruikt, met een `amr`- of
`acr`-waarde die u accepteert (leeg: `amr` `mfa otp hwk swk`, geen `acr`). **Uit** negeert het.
**Vastleggen** (de standaard) laat het inloggen doorgaan en schrijft een beveiligingsgebeurtenis,
`admin.login.mfa_missing`, met de sleutel van de provider en zonder persoonsgegevens.
**Afdwingen** weigert het inloggen met de melding dat het account geen tweede factor laat zien.
De proeflogin toont of een tweede factor zichtbaar was; kies **Afdwingen** pas na een proeflogin
met MFA die *ja* zegt, anders sluit u alle beheerders van de organisatie buiten.

## Domeinen

Onder **Domeinen** bepaalt de superuser welke e-maildomeinen bij deze provider horen; een
domein dekt ook zijn subdomeinen. Zodra de host organisatieproviders toestaat
(`ORGANISATION_IDPS_ENABLED`) en een aangezette provider een geverifieerd domein heeft, vraagt
het inlogscherm eerst om het **werk-e-mailadres of de inlognaam**. Wie een adres op een domein
van deze provider invult, logt daar in; elk ander adres, en elke inlognaam onder het
achtervoegsel van de ingebouwde identiteitsprovider, gaat naar de platformprovider. Via
**Inloggen met een platformaccount** slaat u die vraag over.

Een login via deze provider lukt alleen als het ID-token een bevestigd e-mailadres
(`email_verified`) op een van haar eigen domeinen bevat, en geeft alleen rechten binnen deze
organisatie. Zet u de provider uit, dan eindigen de sessies die via haar zijn begonnen bij het
volgende verzoek.

Wie via deze provider is ingelogd en opnieuw moet inloggen voor een wijziging, of uitlogt, gaat
weer naar deze provider, nooit naar de vraag om het e-mailadres. Staat de schakelaar op de host
uit, dan meldt deze pagina dat: u kunt providers en domeinen dan al voorbereiden, maar iedereen
logt nog in bij de platformprovider.

1. Vul het domein in (bijvoorbeeld `acme.nl`) en kies **Domein toevoegen**.
2. Laat de organisatie het getoonde TXT-record in haar DNS zetten: naam
   `_openplanner-challenge.<domein>`, waarde `openplanner-domain-verification=…`.
3. Kies **Controleren**. Wordt het record gevonden, dan staat het domein op **Geverifieerd**.

Een domein hoort bij één provider op de hele installatie. Het achtervoegsel van de ingebouwde
identiteitsprovider (standaard `openplanner.internal`, en alles daaronder) is gereserveerd
voor het platform en kan niet worden geclaimd. Verdwijnt het record later, dan staat het
domein op **Record verdwenen, routeert nog** (de worker controleert elk geverifieerd domein elke 24 uur, *Herhaalcontrole logindomeinen*, en meldt een verandering als systeemgebeurtenis); na de ingestelde tolerantie (standaard 7 dagen,
*Tolerantie verdwenen domeinrecord*) wordt het **Vervallen** en gaan logins weer naar de
platformprovider. **Verwijderen** geeft het domein direct vrij.

## Sleutel roteren, aan- en uitzetten, verwijderen

**Sleutel roteren** maakt een nieuw sleutelpaar; de oude publieke sleutel blijft 24 uur in
het JWKS staan, zodat een lopende uitwisseling niet breekt. **Uitzetten** en **Verwijderen**
beëindigen de logins via deze provider (bij verwijderen ook het secret en de sleutels).
Elke wijziging staat in het auditlog met de sleutel van de provider, nooit met een geheim.
