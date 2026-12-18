# Airony | Fra Open WebUI til en anbefalt modellprofil

Miniguide for sammenlignbare modelltester

**Målet er å gi en ny bruker et testet utgangspunkt for en bestemt maskin.** Brukeren skal kunne endre innstillingene i Open WebUI og bevare resultatet som JSON. Git skal inneholde oppskriften, modellidentiteten og målingene. Installasjonsprogrammet laster ned modellvektene separat.

## Slik tester du én endring

1. **Velg kontrollprofil.** Noter maskinvare, programversjoner, profil-ID, modellens fulle digest og gjeldende innstillinger. Behold en urørt kopi. Gjør forsøket på en separat testprofil.
2. **Velg hva som skal bli bedre.** Eksempelvis kortere ventetid ved fortsatt 10/10 riktige felt og ren JSON. Velg én variabel, for eksempel MTP 2 eller 4. Hold resten fast.
3. **Kontroller de tre nivåene i Open WebUI.** Bruk tabellen nedenfor. Start en ny chat og se etter riktig modell og aktivt verktøy før du sender oppgaven.
4. **Kontroller hva som faktisk kjører.** For PyTools må du følge innstillingen gjennom gateway og backend til Ollama. Sammenlign med det runneren rapporterer. Merk felt du ikke får bekreftet som uavklart.
5. **Gjenta samme oppgave.** Bruk identisk tekst og innlimingsmåte. Kontroller SHA256 på lagret brukermelding. Mål kalde og varme starter hver for seg. Ved varm test skal samme runner være lastet før og etter. Veksle mellom kandidat og kontroll og oppgi antall forsøk, median og spenn.
6. **Vurder hele svaret.** Registrer første verktøyresultat og endelig råsvar separat. Kontroller tall, enheter og format. Ta med feil og omkjøringer. Bruk Open WebUIs sluttid minus starttid for ventetid. Summer genererte tokens over alle modellkall.
7. **Bevar kandidaten.** Eksporter den valgte profilen privat, les filen tilbake og kontroller SHA256. Før anbefalingen endres, importer i et isolert miljø og gjenta testen. Ved avvik beholder du den tidligere anbefalingen.

## Hva må holdes fast?

| Nivå | Kontroller før forsøket |
|---|---|
| Administrator | Tilgjengelige modeller, leverandør, globale verktøy, Code Interpreter og globale standardvalg |
| Bruker og chat | Valgt modell, aktiv Code Interpreter, automatisk tittel og tagger, direkte tekst eller vedlegg |
| Modell | Systemprompt, funksjoner, standardverktøy, temperatur, seed, kontekst, genereringsgrense, tråder, MTP og thinking |

En tillatt funksjon kan være avslått i den aktuelle chatten. Kontroller også om verktøyet faktisk ble kalt. Ta vare på versjon eller kontrollsum for systemprompten.

## Mal for testlogg

| Felt | Det du skal registrere |
|---|---|
| Testmiljø | Prosessortype, tilgjengelig minne, eventuell GPU og programversjoner |
| Testgrunnlag | Git-revisjon, profil, modelldigest og kontrollsum for oppgaven |
| Variabel | Opprinnelig og ny verdi, forventet effekt og krav for å godkjenne endringen |
| Kjøring | Kald eller varm start, aktiv kontekst og antall forsøk |
| Resultat | Riktige felt, verktøykall, feil, omkjøringer og opprydding |
| Tid | Tid til første token og til ferdig svar, median og spenn |
| Konklusjon | Hva målingene viser og hva som gjenstår å teste |

## Fra lokal profil til Git

Bevar modell-ID, innstillinger og relevante standardvalg. Registrer forskjeller mellom profil, gateway, backend og aktiv modell. Skill mellom manglende verdi, null, tomt objekt og avslått funksjon.

Gjennomgå innholdet før lokal commit. Utelat nøkler, bruker-ID-er, privat innhold, chatlogger og maskinspesifikke hemmeligheter. Lag en lesbar endringsoversikt og kontroller at kun ønskede filer følger med. La Git bevare eldre versjoner. Synkroniser bare godkjente commits. Test installasjon fra den samme revisjonen som skal anbefales.
