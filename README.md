# EntropyMix

Tilamikseri Behringer XR18:lle ja X32/M32:lle: vapaasti sijoitettavat kaiuttimet
(XR18: enintään 6, X32/M32: enintään 16), lähteet palloina tilassa, Entry-autopan,
crossfader ja X-Touch-tuki. XR18 toimii DJ-mikserinä ja tekee kaiken
äänenkäsittelyn. Tämä ohjelma on pelkkä ohjauslogiikka: se laskee jokaiselle
kanavalle lähetystasot kaiuttimiin sijainnin perusteella ja lähettää ne OSC:llä.
Jos ohjelma kaatuu, ääni jatkuu viimeisillä arvoilla.

```
X-Touch (USB, MC-tila) ─┐
Puhelin / tabletti ─────┼─> entropymix (Raspberry Pi tai läppäri) ──OSC──> XR18 ──> aux-väylät = kaiuttimet
                        │                                                        aux 5      = subi
```

## 0. Mikseri ja kaiutinmäärä

Kaiutinmäärää rajoittaa mikserin väylien määrä, koska jokainen kaiutin on oma aux-/mix-väylänsä:

| `[mixer] model` | Mikserit | Väyliä | Kaiuttimia (subilla) | OSC-portti |
|---|---|---|---|---|
| `xr18` | XR18, X18, XR16, XR12 | 6 | 6 (5) | 10024 |
| `x32` | X32, M32 (myös Compact, Producer, Rack) | 16 | 16 (15) | 10023 |

8 kaiutinta tai enemmän vaatii siis X32/M32:n. X32-profiili käyttää samoja OSC-osoitteita
kuin X Air -sarja (erot: väylät `/bus/01`, esivahvistimet `/headamp/000`); sitä ei ole
vielä testattu oikealla mikserillä.

## 1. XR18:n asetukset X-Air Editissä (kerran)

1. **Kanavien linkitys pois** kaikilta lähdekanavilta (1–2, 3–4, …). Linkitettynä
   XR18 kopioi lähetykset parille, eikä stereon puoliskoja voi sijoittaa erikseen.
2. **Aux 1–4 monoina**, väylien linkitys pois. Lähtö 1 = etu-vasen, 2 = etu-oikea,
   3 = taka-vasen, 4 = taka-oikea.
3. **Lähetykset post-fader** väylille 1–5 (väylän asetuksista "Tap: Post").
   Kanavafaderi toimii silloin kanavan kokonaistasona.
4. **Aux 5 subille.** Ohjelma asettaa jokaisen kanavan lähetyksen siihen 0 dB:iin.
   Alipäästö subin omasta DSP:stä tai väylän EQ:sta, ylipäästö topeille EVERSEjen sovelluksesta.
5. Tallenna snapshot, jotta asetukset löytyvät seuraavalla kerralla.

Ohjelma asettaa itse lähdekanavien EQ:n: kaista 1 basso (hylly 100 Hz),
2 keski (1 kHz), 3 disku (hylly 8 kHz) ja 4 DJ-suodin.

## 2. Asennus

Python 3.11 tai uudempi (Raspberry Pi OS Bookworm käy).

```bash
cd entropymix
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Raspberry Pi:llä `python-rtmidi` voi vaatia: `sudo apt install libasound2-dev libjack-dev`.

## 3. Käyttö

Muokkaa `config.toml`: XR18:n IP-osoite, lähteet ja niiden kanavat.

```bash
python -m entropymix config.toml
```

Avaa puhelimella tai tabletilla `http://<koneen-ip>:8080`. Vasemman yläkulman piste
muuttuu oranssiksi, kun XR18 vastaa.

**Testaus ilman mikseriä:** käynnistä `python tools/fake_xr18.py`, aseta
konfiguraatioon `ip = "127.0.0.1"` ja käynnistä ohjelma. Simulaattori tulostaa viestit.

**Testit:** `python -m pytest tests`

## 4. Selainnäkymä (englanniksi)

Tumma teema on oletus, ◐-napista vaalea (valinta muistetaan selaimessa).

- **Kenttä on kehä:** lähteet liikkuvat ympyrän sisällä. Raahaa lähdettä, kaksoisnapautus
  keskittää, toinen sormi stereolähteen päällä säätää leveyttä ja kiertoa.
- **Lähteet ovat palloja:** stereolähteen pallon säde on stereoleveys ja L/R ovat kehällä.
  Valitun lähteen kehällä oleva ■-tarttuma säätää leveyttä ja kiertoa yhdellä vedolla
  (monolähteellä levitystä). Levitys (spread) näkyy pehmeänä hehkuna pallon ympärillä.
- **Taso näkyy tilassa:** keskipiste on aina kanavan värinen. Hehkun voimakkuus ja kehän
  paksuus ja peittävyys seuraavat tasoa (faderi × crossfader). Hiljaisen lähteen kehä on
  haalea katkoviiva, ja syy lukee pallon alla: **MUTED**, **OFF** tai **XF**.
- **Kaiuttimen kehä:** jokaisen kaiuttimen ympärillä oleva kaari näyttää, kuinka paljon
  valittua lähdettä siitä soi (täysi kehä = 0 dB, tyhjä = −30 dB).
- **Liuskat:** faderi (sama asteikko kuin XR18:ssa, 0 dB 75 %:ssa) ja Cue. Liuskaa
  napauttamalla lähde valitaan. **EQ · Mute** -nappi avaa kaikkiin liuskoihin pienet
  H/M/L-nupit ja Mute-napin (valinta muistetaan). Suljettunakin muten tila näkyy: liuska
  himmenee ja tason tilalla lukee MUTED. Kolmen palkin merkki nimen alla näyttää, mitkä
  EQ-kaistat ovat käytössä, ja F suotimen.
- **Oikea paneeli:** lähteet välilehtinä. Ylhäällä Cue ja Center. Ryhmät: *Space* (Width,
  Rotate, Spread), *Motion* (Off/Orbit/Spin/Drift/Swing, Rate, Size), *Entry* ja taitettava
  *Channel* (Filter, High, Mid, Low, Trim, Mute, EQ flat). Taitetun Channel-ryhmän otsikossa
  näkyy tiivistelmä, esim. `LP 0.30 · LOW +4.0`, ja muten aikana MUTED-merkki näkyy tason alla. Nuppia vedetään ylös/alas, shift hienosäätää,
  kaksoisnapautus palauttaa oletuksen, hiiren rulla toimii myös.
- **Entry (autopan):** lähteelle valitaan tulopiste eli katoamispiste, joka piirretään
  lähteen pienoisversiona (haalea täyttö, katkokehä, pieni ydin ja numero). Virtaava katkoviiva ja nuoli näyttävät
  katoamissuunnan kohteesta pisteeseen. Pistettä voi raahata millä tahansa lähteellä. Sitä raahataan kentällä, tai
  *Pick point* asetetaan napauttamalla kenttää. Kun *Autopan* on päällä, faderi ohjaa tilaa:
  alhaalla ääni on kapeana pisteenä tulopisteessä (ja katoaa siihen), nostettaessa se liukuu
  kohdesijaintiinsa (rengas) ja levenee. Aivan ylhäällä levitys on *Bloom*-arvossa. 0 dB:ssä
  matkasta on kuljettu 75 %. Toimii myös X-Touchin ja XR18:n omilla fadereilla, ja
  yhdessä liikkeiden kanssa (liike määrää kohteen).
- **Scenes:** Store tallentaa sijainnit, liikkeet ja EQ:t, Recall lataa ne muuttamatta
  faderitasoja, ettei kohtauksen vaihto keikalla yllätä äänenvoimakkuudella.

## 5. Tulot (Setup → Inputs)

Lähteitä voi olla 1–8. Setup-näkymän **Inputs**-osiossa määrä vaihdetaan +/−-napeilla tai
pikanapeilla 2 / 4 / 6, ja jokaiselle valitaan nimi ja mikserin kanava: stereopari (XR18: 1–2 … 15–16,
X32: … 31–32) tai monokanava. Valikko näyttää vain vapaat kanavat. Asetukset tallentuvat
`inputs.json`-tiedostoon, joka ohittaa `config.toml`:n `[[source]]`-taulukot. Poistetun tai
vaihdetun kanavan lähetykset kaiuttimiin nollataan, ja uusi kanava saa EQ- ja reititysasetukset.

Faderiliuskat jakavat tilan lähteiden määrän mukaan: kahdella lähteellä liuskat ja faderit
ovat isoja, kahdeksalla kapeampia. Faderinupit ovat kanavan värisiä.

## 5a. Crossfader

Crossfader on liuskojen yläpuolella samalla rivillä EQ · Mute -napin kanssa:
**A ▾** · crossfader · **B ▾**. Päiden napit näyttävät puolen lähteet värillisinä
pisteinä, ja aktiivinen puoli korostuu. Napautus avaa valikon, jossa lähteet ruksataan
puolelle (lähde voi olla vain toisella puolella; ruksaamaton = Thru, crossfader ei
vaikuta) ja valitaan käyrä. Saman valinnan voi tehdä Source-paneelin A / Thru / B
-napeilla. Crossfaderin kaksoisnapautus keskittää. Käyrät:

- **Smooth** – tasainen teho, keskellä molemmat −3 dB.
- **Dipless** – molemmat täysillä keskelle asti, sitten tasatehopudotus.
- **Cut** – lähes kytkin (häivytys vain reunan viimeisillä 8 %:lla), scratch-tyyliin.

XR18:ssa ei ole crossfaderia, joten ohjelma kertoo sillä jokaisen kanavan kaiutin- ja
sublähetykset. XR18:n faderit eivät liiku, joten palaute ja moottorifaderit pysyvät oikein.
Jos lähteellä on Entry-autopan päällä, crossfader ohjaa sitäkin: pois häivytettävä lähde
vetäytyy tulopisteeseensä ja tuleva levittyy tilaan. Kentällä häivytetty lähde himmenee.
X-Touchissa crossfaderia ohjataan jog-kiekolla.

## 5b. Kaiutinasettelu ja panorointi

Kaiuttimet voi sijoittaa vapaasti. Paina **Setup**, raahaa kaiuttimia kentällä
ja valitse jokaiselle aux-väylä. Asettelu tallentuu `layout.json`-tiedostoon (ohittaa
`config.toml`:n `[[speaker]]`-taulukot), joten jokaiselle keikkapaikalle voi pitää oman.
Kaiuttimia voi olla yhtä monta kuin mikserissä on väyliä (XR18: 6, X32: 16). Subin väylä on
varattu, joten XR18:lla subin kanssa topeille jää viisi väylää. Kuuteen toppiin: `sub = 0` ja
subi esim. Main LR:stä.

Panorointitavat:

- **DBAP (etäisyys, oletus).** Jokaisen kaiuttimen taso lasketaan etäisyydestä lähteeseen.
  Ei kuuntelupistettä eikä sweet spotia, toimii millä tahansa epäsäännöllisellä sijoittelulla.
  Paras, kun yleisö on keskellä ja liikkuu. *Vaimennus* (dB per etäisyyden kaksinkertaistus)
  määrää, kuinka terävästi ääni paikantuu; 6 dB on luonnollinen, 9–12 dB tarkempi.
  *Pehmennys* estää äänen hyppäämisen yhteen kaiuttimeen sen kohdalla.
- **VBAP (suunta).** Ääni panoroidaan kentän keskipisteestä katsottuna kahden vierekkäisen
  kaiuttimen väliin. Tarkempi suunta keskellä seisovalle, mutta reunoilla seisova kuulee
  lähimmän kaiuttimen. Lähellä keskipistettä ääni levittyy kaikkiin.

Valmiit asettelut (Square, Diamond, Stereo + rear, 5.0, Hexagon, Octagon) sijoittavat kaiuttimet
kehälle ja jakavat vapaat aux-väylät järjestyksessä.

Kaikki tavat ovat equal-power: kokonaisvoimakkuus pysyy samana, kun ääni tai kaiutin liikkuu.

## 6. X-Touch

Käynnistä X-Touch **MC-tilassa** (pidä CH1 SELECT pohjassa virran kytkeytyessä ja valitse MC,
liitäntä USB). Ohjelma löytää sen automaattisesti, myös kesken ajon kytkettynä.

| Ohjain | Toiminto |
|---|---|
| Faderit 1–8 | lähteiden faderit (moottorit seuraavat muutoksia) |
| Master-faderi | master (aux 1–4 + subi) |
| V-Pot | valittu parametri, painallus palauttaa oletuksen |
| TRACK / SEND / PAN / PLUG-IN / EQ / INST | V-Potit säätävät: X / Y / leveys / kierto / suodin / liikkeen nopeus |
| REC | liike päälle/pois |
| SOLO / MUTE | cue / mute |
| BANK ◀ ▶ | lähteet 9–16 |
| Jog-kiekko | crossfader |

Näytöillä näkyy lähteen nimi ja säädettävän parametrin arvo. Näyttöjen taustaväri on
sama kuin lähteen väri selainnäkymässä (punainen, valkoinen, sininen, vihreä, keltainen,
syaani, magenta). Värit lähetetään Behringerin MC-tilan sysexillä `F0 00 00 66 14 72 c1..c8 F7`;
tämä on yhteisön dokumentoima, joten tarkista ensimmäisellä kerralla, että värit vaihtuvat.

## 7. Puhelin ja pieni tabletti

Alle 900 px leveällä näytöllä (iPhone, iPad mini pystyssä) ja matalalla vaakanäytöllä
näkymä vaihtuu sovellusmaiseksi: kenttä ylhäällä ja alareunassa välilehdet
**Mix** (faderit), **Source** (valitun lähteen nupit), **Speakers** (asettelu) ja
**Scenes** (kohtaukset, master, teema). Sivu ei vieritä; sisältö vierittää omalla alueellaan.
Vaakasuunnassa kenttä on vasemmalla. Safarissa *Jaa → Lisää Koti-valikkoon* avaa
näkymän koko näytölle ilman selaimen palkkeja.

## 8. Tarkistettavaa ensimmäisellä XR18-testillä

Koodi on testattu simulaattoria vasten, ei vielä oikeaa XR18:aa. Tarkista nämä:

- EQ-kaistan tyyppinumerot (0 = LCut … 5 = HCut) ja että DJ-suodin kuulostaa oikealta.
- Cue-osoite `/-stat/solosw/NN` sytyttää soolon.
- Trim (`/headamp/NN/gain`) toimii vain, jos kanavan lähde on analogiatulo NN.
- **Viestimäärä:** yksi liikkuva stereolähde tuottaa noin 240 viestiä sekunnissa.
  Jos XR18 alkaa takkuilla monen yhtäaikaisen liikkeen kanssa, laske `TICK_HZ`
  tiedostossa `entropymix/engine.py` 30:stä 20:een.
- Kuuluuko nopeassa liikkeessä porrastusta. Jos kuuluu, nosta `TICK_HZ`:ää tai hidasta liikettä.

## Rakenne

```
entropymix/xair.py      OSC-yhteys ja Behringerin arvomuunnokset
entropymix/spatial.py   panorointi (DBAP, VBAP) ja valmiit asettelut
entropymix/model.py     lähteet, parametrit ja liikkeet
entropymix/engine.py    tila, lähetystasot, palaute XR18:sta, kohtaukset
entropymix/web.py       HTTP + WebSocket
entropymix/static/      selainnäkymä
entropymix/xtouch.py    X-Touch (Mackie Control)
tools/fake_xr18.py   XR18-simulaattori
```
