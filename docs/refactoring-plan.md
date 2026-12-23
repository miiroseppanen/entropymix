# EntropyMix: refaktorointisuunnitelma ja yön toteutus

23.12.2026 · lähtökohta `main` 769e83e · toteutettu osuus branchissa `night`

## Tiivistelmä

Tilaus pyysi suunnitelmaa ilman koodimuutoksia. Yön pyyntö oli laajempi: yksi testattava versio aamuksi. Siksi osa suunnitelmasta on jo tehty tässä branchissa, ja tämä dokumentti kertoo mitä havaittiin, mitä tehtiin, mitä jätettiin ja mistä jatketaan. `main` on koskematon.

**Kolme ensimmäistä työtä tästä eteenpäin**

1. Kuuntele ja mittaa branch oikealla Macilla (TESTING 48–52). Kaikki luvut alla ovat kontista ilman äänilaitetta.
2. Aja sama eleestä ääneen -mittaus silmukkakaapelilla sekä Macilla että XR18:lla.
3. Vaihda ohjainten Hold, Return ja ele samaan sisääntuloon kuin selaimessa myös DDJ:llä ja X-Touchilla oikeilla laitteilla kokeillen. Palvelimessa määritelmä on jo yksi.

**Tärkein riski.** XR18-polulla lähetetty viesti ei ole vahvistettu tila. Mikseri ei kuittaa lähetystasoja, joten katkon jälkeen tiedetään vain, että mikseri taas vastaa. Branch näyttää paikan vahvistamattomana katkon ajan ja lähettää omat paikkansa uudelleen, mutta todellinen toteutuminen selviää vain mittaamalla.

**Mitä en vielä muuttaisi.** `engine.py` pysyy yhtenä moduulina. Se on iso, mutta sen tila on yhden säikeen omistuksessa ja jokainen testi ajaa sitä sellaisenaan. Jako kannattaa vasta, kun uusi käyttötapaus oikeasti vaatii sitä.

## 1. Nykytila: yhden liikkeen matka

```
selain / DDJ / X-Touch / MIDI
   │ websocket-viesti: web.py WebUI.handle            asyncio-säie, yksi prosessi
   ▼
Engine.grab / shot / hold / return_home / set_param   tilan omistaja: Engine ja model.Source
   ▼
Engine._loop → _tick, 30 Hz (60 Hz kun ääni on kädessä paikallisesti)
   │  Source.tick: liike + ele + käsi → eff_x, eff_y
   │  spatial: paikka → kaiutingainit
   ▼
Engine._send_spatial → XAir.send (kanoninen X Air -OSC)
   ├── XR18: jono osoitteittain, uusin arvo voittaa, 1000 viestiä/s ─ UDP ─► mikseri tekee äänen
   ├── This computer: LocalMixer → GainBank (jaettu muisti) ─► ääniprosessi: callback 256 näytettä
   ├── Demo: DemoMixer, vastaukset ja mittarit laskettuja, ei ääntä
   └── Visual only: sama kuin This computer, lähtö hiljaa, tulo vain mittareille
   ▼
paluu selaimeen: "motion" 20 Hz, "meters" 10 Hz, "tx" vähintään 1 Hz (linkki, tahti, moottorin kunto)
```

| Asia | Omistaja | Kello | Huomio |
|---|---|---|---|
| Lähteen tila | `model.Source`, vain asyncio-säie | `time.monotonic` | selain ja ohjain eivät kirjoita suoraan |
| Liikkeen vaihe | `Engine._src_beats`, deckikohtainen | Mixxxin tai tiedoston BPM, muuten taputus | tahdin 1 on eri tieto, ks. kohta 4 |
| Paikalliset gainit | `GainBank` | ääniprosessin lohko | kirjoittaja Engine, lukija callback |
| Ääninäytteet | ääniprosessi (paikallinen) tai XR18 | äänilaitteen kello | BlackHolen poikkeama korjataan puskurissa `Ring` |
| `layout.json`, `live.json`, `scenes.json` | Engine, atominen kirjoitus | – | `live.json` saa uudet kentät `show` ja `gestures`; vanha tiedosto luetaan sellaisenaan |
| `local/guest-channels.json` | ulkopuolinen ohjelma (Invisible Wall) | – | EntropyMix vain lukee sen |

Mixxx lähettää nyt deckin BPM:n ja tiedon soitosta (`tools/mixxx/EntropyMix-Tempo.js`). Iskupaikkaa tai tahdin alkua se ei lähetä.

## 2. Havainnot ja mitä niille tehtiin

Näyttö: **T** toistettu ajamalla, **K** koodihavainto, **R** riski, jota ei toistettu.

| Havainto mainissa | Näyttö | Seuraus soittajalle | Branchissa |
|---|---|---|---|
| Paikallinen summa leikattiin `np.clip`illä | T: neljä samaa lähdettä, särö −12,7 dB, 67 % näytteistä katossa | karhea ääni juuri kun kaikki soi | linkitetty rajoitin, särö −46,9 dB, huippu −0,3 dBFS, lisäviive 1,5 ms |
| Kaiun häntä jäi muistiin kun paluu suljettiin | T: 20 s myöhemmin avattuna −9,8 dBFS vanhaa häntää | vanha kaiku hyppää esiin | efekti soi loppuun, sitten nollautuu: hiljaisuus |
| Audiolohko saattoi nähdä kahden päivityksen gainit sekaisin | K | pieni tasonytkähdys | neljän paikan vaihto versionumerolla, vanhaa paikkaa ei kirjoiteta sen ollessa luettavana |
| Gainit seurasivat lohkoittain, liikkeessä porras | T: karheus −35,9 dB | hienoinen rahina liikkeessä | 12 ms seuranta, −43,3 dB |
| Efektin vaihto rakensi efektin callbackissa | K | mahdollinen katko | rakennetaan sivussa, vaihto ristihäivyttäen |
| Leveyden säätö kesken eleen lopetti eleen ja hyppäytti äänen kotiin | T | hyväksymiskoe epäonnistui | ele jatkuu, leveys muuttuu matkalla |
| Uudelleenkytkentä kirjoittaa koko mikserin asetukset | T | keikalla vieraskanava tai käsisäätö voi muuttua | keikkalukossa lähetetään vain omat paikat ja master. Ilman lukkoa ennallaan, koska se on aiempi päätöksesi |
| Mixxx-deck ilman BlackHolea soittaa mallisilmukan | K | yllätysääni | lukossa katoava deck on hiljaa. Deck, joka on soittanut mallisilmukkaa koko ajan, jatkaa |
| Poikkeus pääsilmukassa pysäytti kaiken liikkeen | K | liike kuolee, ääni jää | yksi virheellinen askel ohitetaan ja kirjataan |
| Taputus ei tasannut deckien omia kelloja | K | synkka vinossa | korjattu |
| Esityksen (Go) pehmeä vaihto käytti yhteistä kelloa | K | väärä kesto eritempoisella deckillä | korjattu |
| Vanha jonotettu liike XR18:lle Returnin jälkeen | T: ei toistu | – | jono korvaa jo arvot osoitteittain, ei työtä |

Mittaukset: `python tools/bench_audio.py`. Callbackin aika samassa kontissa, budjetti 5,8 ms: p50 0,42 → 0,68, p95 0,53 → 0,90, p99 0,73 → 1,2, maksimi 1,74 → 3,07 ms, ylityksiä 0. Parempi ääni siis maksaa noin puolet lisää laskentaa, ja varaa jää.

Eleestä ulostuloon, `python tools/latency.py`: käsiviestistä paikalliseen äänilohkoon mediaani 53 ms ja p95 58 ms, ja ääni on vaihtanut puolta 85 ms kohdalla (käden tasoitus on mukana). Simuloidulle XR18:lle ensimmäinen viesti lähtee mediaanissa 26 ms:ssa, p95 40 ms. Lukuihin eivät kuulu selain, Wi‑Fi, äänilaitteen puskuri, muunnin, itse XR18 eikä ilma.

## 3. Yksi määritelmä: Hold, Return ja päästäminen irti

Toteutus `Engine.hold`, `return_home`, `let_go`, `_call_off`; testit `tests/test_performance.py`. Return palauttaa paikan, leveyden, kulman, blurrin ja Everywheren. Fader, mute, EQ, cue, booth ja crossfader säilyvät aina.

| Tila | Tapahtuma | Uusi tila | Peruuntuu | Ulostulo | Mitä näkyy |
|---|---|---|---|---|---|
| levossa kotona | Return | sama | – | ei muutosta | Home himmeänä |
| ele käynnissä | leveys, koko, fader | ele jatkuu | – | muuttuu pehmeästi | luku ja säädin |
| ele käynnissä | Hold | paikallaan | paluu kotiin, odottava ele | jää siihen missä on | "Held: Back 6 m", kotirengas ja lanka |
| ele käynnissä | uusi ele | uusi ele | edellinen | ei hyppyä, vanha hälvenee uuden alle | uusi rata |
| pidetty | Return | liukuu kotiin | – | pehmeä | liuku, sitten paikka |
| liukuu kotiin | Return uudelleen | sama | – | jatkaa | sama |
| liukuu kotiin | uusi ele | ele alkaa matkalta | loput liu'usta | ei hyppyä | uusi rata |
| jatkuva liike | ota käteen | kädessä | – | seuraa kättä | "In your hand" |
| jatkuva liike kädessä | päästä: Home | palaa liikkeeseensä | – | pehmeä | liikkeen nimi |
| kädessä | päästä: Stay | paikallaan | jatkuva liike | jää | "Held" |
| kädessä | päästä: Loop | oma ele kiertää | – | jatkaa kädestä | "round and round" |
| kädessä | Hold tai Return muualta | Hold tai Return voittaa | käsi | jää / liukuu | käsi irtoaa |
| kädessä | selain katoaa | liukuu kotiin | käsi | pehmeä | muilla "Gliding home" |
| odottaa ykköstä | Hold, Return, käsi, In/Out, scene | levossa | odottava ele | ei muutosta | odotus poistuu |
| odottaa ykköstä | deck pysähtyy tai kappale vaihtuu | levossa | odottava ele | ei muutosta | "Tap the 1" |
| mikä tahansa | mikseri ei vastaa | sama tavoite | – | mikseri pitää viimeisen | piste jää viimeiseen vastattuun paikkaan, katkoviiva |
| mikä tahansa | mikseri palaa | sama tavoite | – | liuku viimeisestä paikasta 4 iskussa | piste jatkaa |

## 4. Tahti

BPM kertoo nopeuden, ei ykköstä. Ykkönen tunnetaan vain, kun se on napautettu (The 1) tai kun tietokone soittaa itse tekemäänsä silmukkaa. Oman tiedoston ykkönen muistetaan paikkana tiedostossa. Se unohdetaan, kun deck pysähtyy, tempo hyppää yli 4 % tai tempon lähde vaihtuu. Odottava ele perutaan silloin mieluummin kuin aloitetaan väärällä iskulla.

Mixxx osaisi kertoa iskun (`beat_active`, `beat_distance`), mutta ei tahdin ykköstä. Iskutieto pitäisi napautetun ykkösen paikallaan pitkässä setissä. Se vaatisi muutoksen Mixxxin puolella olevaan kartoitukseen, joten jätin sen erilliseksi työksi 3 (kohta 6).

## 5. Rakenne: A vai B

| | A: nykyiset moduulit, selkeä omistus | B: yhteinen esityslogiikka ja sovittimet |
|---|---|---|
| Viive | ennallaan | ennallaan |
| Testattavuus | hyvä: koko moottori ajetaan käsin käännettävällä kellolla | hieman parempi |
| Riski | pieni, muutos kerrallaan | iso: noin 4 000 riviä liikkuu yhtä aikaa |
| Hyöty soittajalle | heti | vasta myöhemmin |

**Valinta A.** Sovitinraja on jo olemassa: kaikki lähdöt syövät samaa kanonista OSC:tä. Paikallinen audio ei silti jaa aikamallia sen kanssa, koska gainit luovutetaan kokonaisina ja callback tasoittaa ne itse. Uusia moduuleja tuli yksi, `gesture.py` (käsin tehdyn eleen siivous ja toisto). Ei uusia riippuvuuksia, protokollia tai prosesseja.

Ennalleen jäävät: `spatial.py`, mikseriajurit, scenejen tiedostomuoto, Invisible Wall omana projektinaan ja sen lukusuhde `guest-channels.json`iin.

## 6. Työjono

Hyöty / vakavuus / koko / epävarmuus.

| | Työ | Tila | Arvio |
|---|---|---|---|
| P0 | Lähtötason mittaus eleestä ulostuloon | osin: ohjelman sisällä mitattu, silmukkakaapeli puuttuu | iso / – / S / pieni |
| P0 | Keikkalukko palvelimella | tehty, testattava XR18:lla | iso / iso / – / keski |
| P0 | Paikallisen moottorin ääni ja aikabudjetti | tehty, kuuntelematta | iso / iso / – / keski |
| P0 | 8 tunnin ajo molemmilla poluilla | `tools/soak.py --minutes 480` valmiina, ajamatta | iso / iso / S / pieni |
| P1 | Play-näkymä soittopintana, ele kädestä, omat eleet, ykkönen | tehty | iso / – / – / keski |
| P1 | 1. Sama ele ohjaimelta: valojen odottava ja käynnissä oleva tila | palvelin valmis (Learn: Tap the 1, First favourite move) | keski / pieni / S / laite tarvitaan |
| P1 | 2. Return-kohde ohjaimella ennen painallusta (pitkä painallus?) | avoin | keski / pieni / S / keski |
| P1 | 3. Mixxxin isku tempon rinnalle | avoin | keski / keski / S / keski |
| P2 | Esityksen sovitus toiseen kaiutinmäärään | koordinaatit ovat jo tilan, eivät kanavien. Puuttuu esikatselu ennen käyttöönottoa | keski / pieni / M / keski |
| P2 | Tilallinen efekti | paikallisesti leveä stereopaluu tehty, tasosovitettu vertailu kuuntelematta | keski / pieni / S / keski |
| P2 | Moments-ketjut ja osittaiset siirtymät | jätetty: ensin selviää, riittääkö oma ele | ? / pieni / L / iso |
| P3 | Taajuusriippuva liike, Spat5, yleisöalueen tasaisuus | jätetty | tutkimus |

## 7. Testit

| | Simulaatio | Paikallinen audio | Fyysinen XR18 |
|---|---|---|---|
| Automaatti | `pytest`, 205 testiä | `tests/test_localaudio.py`, `tools/bench_audio.py` | – |
| Rasitus 15 min | 938 komentoa, 267 kättä, 18 verkkokatkoa: kaikki kotona, faderit ennallaan | 1099 komentoa, 292 kättä: kaikki kotona, ei hiljaisuutta, muisti 123 → 124 Mt | ajamatta |
| 8 h | ajamatta | ajamatta | ajamatta |
| Viive | mediaani 26 ms, p95 40 ms | mediaani 53 ms, p95 58 ms | silmukkakaapeli, ajamatta |
| Kuuntelu | – | TESTING 48, 49 | TESTING 50 |

Puskuri 256 näytettä, 44,1 kHz, viisi lähdettä ja yksi efektipaluu, Linux-kontti neljällä ytimellä.

Rasitusajossa 0,07 % lohkoista ylitti budjetin kellon mukaan (117 / 158 400, enimmillään 11 ms). Tarkistin syyn: callbackin oma laskenta oli ylityksissäkin enintään 2,2 ms, ja samassa kontissa pelkkä tyhjä ajastettu silmukka viivästyi samalla tavalla, jopa 25 ms. Kyse on kontin vuoronjaosta. Macilla asia on silti tarkistettava, ja `soak.py` erottaa nyt nämä kaksi. Samalla ääniprosessi luovuttaa Pythonin lukon callbackille heti eikä siivoa muistia kesken soiton.

Hyväksymisrajat 8 tunnille: 0 tahatonta ääntä, 0 kirjoitusta vieraskanaville, 0 äänilaitteen ilmoittamaa katkosta normaalijaksolla, p99 alle puolet budjetista, muisti ei kasva ensimmäisen tunnin jälkeen, kaikki äänet kotona ja faderit koskematta lopussa. Raja p99:lle tulee siitä, että kontissa mitattu p99 oli 21 % ja Macilla on muutakin tekemistä. Tahalliset katkot (Wi‑Fi pois, mikserin virta) ajetaan omana jaksonaan.

## 8. Seuraavan muutoksen tehtävänanto

**Mixxxin isku pitää napautetun ykkösen paikallaan.** Ei vaadi mikseriä.

- Käyttäjäperuste: pitkässä setissä tempon pyöristys (0,02 BPM) siirtää laskettua ykköstä. 120 BPM:llä virhe on tunnissa pahimmillaan noin 0,6 iskua.
- Tiedostot: `tools/mixxx/EntropyMix-Tempo.js` (lisää nuotti 2 jokaisesta `beat_active`-noususta), `entropymix/mixxx.py` (vastaanotto aikaleimalla), `Engine._watch_one` (siirrä ykköstä kohti lähintä iskua, enintään 1/8 iskua kerralla).
- Säilyy: ilman uutta nuottia kaikki toimii kuten nyt. Ykköstä ei edelleenkään päätellä iskuista.
- Testit: `tests/test_performance.py` tyyliin tunnin ajo käännettävällä kellolla ja 0,02 BPM virheellä; isku pysyy 30 ms sisällä. Lisäksi puuttuva isku, myöhässä tuleva isku ja deckin vaihto.
- Peruutus: yksi commit, vanha kartoitus kelpaa edelleen.

## 9. Päätökset, jotka ovat sinun

1. Mitä käden irrotus tekee oletuksena? Valitsin Home, koska se on turvallisin kesken setin.
2. Kuuluuko leveys kotiin, eli palauttaako Home myös leveyden? Nyt palauttaa, kuten mainissa.
3. Pitäisikö lukon mennä päälle itsestään, kun soitto alkaa? Nyt se on aina sinun painalluksesi.
