# Fișa de direcție — atelierul 1

> **Inginerie Software 2026–27** · temă opțională, nu se notează.
> Atelierul 1 (S5, 26–30 oct) confirmă direcția în care vă duceți proiectul. Echipele care vin cu fișa au o discuție mai scurtă și mai precisă.
>
> **Cum:** copiați fișierul în rădăcina repo-ului ca `DIRECTIE.md`, completați-l și faceți commit înainte de slotul vostru de atelier. Veniți la atelier cu el în repo.
> **Atelierul:** vom posta un calendar; fiecare echipă își rezervă slotul în intervalul de 4 ore, cu Rareș și Petru.
> **Lungime:** cel mult două pagini. Puncte scurte, nu eseuri.
> **Când:** secțiunile 1–6 după cursul 2 (S3); secțiunile 7–8 după cursul 3 (S4).
> **AI:** permis și declarat (în mesajul de commit), ca la orice livrabil. La atelier, fiecare membru trebuie să poată explica orice rând de aici.
>
> Indicațiile sunt comentarii `<!-- ... -->`: nu apar pe GitHub, le puteți lăsa sau șterge.

| | |
|---|---|
| **Echipa** | Group 53 (AISNA - AI Stock News Analyzer) |
| **Membri** | Tinica Alexandru-Ștefan, Iosif Andrei-Ștefan, Iorga Sebastian-George, efiru |
| **Repo** | https://github.com/inginerie-software-26-27/is2627-proiect-group-53 |

---

## 1. Sistemul, așa cum e acum (as-is)

<!-- Ce face, în 3 propoziții. Pentru cine.
     Starea reală: ce merge, ce e pe jumătate, ce nu merge deloc.
     Cum ați aflat: ce ați citit și ce ați rulat (README, issues, teste, cod). -->

- **Ce face și pentru cine:** AISNA este o aplicație web de suport decizional financiar pentru investitori individuali de retail. Utilizatorul introduce un ticker bursier (ex: AAPL, TSLA), iar sistemul agregă știri recente, generează un rezumat inteligent și o analiză de sentiment prin agenți LLM (OpenAI GPT-4o-mini) adaptate la profilul de risc ales, oferind o recomandare clară de tip Buy / Hold / Sell. Include de asemenea un modul de consiliere pentru portofolii (evaluare diversificare și risc colectiv de sentiment).
- **Starea reală:**
  - *Ce merge:* Agenții backend (`NewsReportAgent` cu răspunsuri structurate prin JSON Schema și ponderare după importanță, `NewsImportanceAgent` hibrid euristic+LLM, `PortfolioAdvisorAgent`), adaptarea promptului la profilul de risc (`Conservative`, `Balanced`, `Aggressive`), recomandarea algoritmică Buy/Hold/Sell, abstracția de provideri (`news_providers.py` cu fallback automat Alpha Vantage → Yahoo Finance `yfinance`), persistența comună pe SQLite (`database.py`) pentru cache-ul incremental de știri cu time-decay exponențial & pruning (`news_collector.py`, `news_decay.py`, `POST /api/v1/stocks/sync`), tranzacțiile de portofoliu (`/api/v1/portfolio/transactions`) și arhiva de analize (`/api/v1/analysis/archive`), suita de teste automate backend (`pytest`: `tests/api` și `tests/evaluation`, inclusiv benchmark-ul adnotat de 45 de știri în `real_news_benchmark.json` cu prag C3 ≥ 80% și latență C1 < 5s), suita frontend Vitest (`StockChart` + offline sync + wiring importanță) și pipeline-ul GitHub Actions CI.
  - *Ce e pe jumătate:* Evaluarea automată din CI folosește un client determinist (`BenchmarkLLMClient`) pentru a evita consumul de tokeni la fiecare push, iar rularea live cu `OPENAI_API_KEY` se execută manual (`python -m app.jobs.run_live_benchmark`); preferințele UI (`profileStorage.js`, `favoritesStorage.js`, `searchHistoryStorage.js`) au rămas stocate local în browser (`localStorage`), spre deosebire de portofoliu și arhiva de analize care sunt sincronizate cu SQLite.
  - *Ce nu merge deloc:* Nu există autentificare/conturi multi-user pentru izolarea datelor pe utilizator și lipsesc alertele push/email automate în timp real la apariția de știri cu impact major.
- **Cum am aflat:** Am inspectat codul sursă (`backend/app/`, `frontend/src/`), documentația (`README.md`, `tools.md`), istoricul de commit-uri/PR-uri, și am rulat local suitele `pytest` (`tests/api`, `tests/evaluation`), `ruff check .`, `npm run lint`, `vitest run` și `npm run build`.

## 2. Direcția (to-be)

<!-- Cel mult trei obiective pentru semestrul acesta: ce întăriți, ce reparați, ce schimbați.
     Pentru fiecare: de ce acum și cum veți ști că l-ați atins. -->

| # | Obiectiv | De ce acum | Cum știm că l-am atins |
|---|---|---|---|
| O1 | Întărirea rezilienței colectării de date financiare (caching persistent și strategie de fallback automat între Alpha Vantage și Yahoo Finance). | Rate limiting-ul pe tier-urile gratuite duce la erori 429 frecvente în analiza acțiunilor la căutări consecutive. | Rularea a 20 de analize de companii consecutive fără nicio eroare de colectare; teste de integrare automate pentru fallback. |
| O2 | Validarea riguroasă a calității agenților AI prin adnotarea unui set real de date de test și metrici automate de grounding/acuratețe în CI. | Evaluarea pe date sintetice nu garantează că rezumatele sunt fidele articolelor în producție și nu previne suficient halucinațiile pe piețe volatile. | Benchmark cu cel puțin 40 de știri reale în suita de evaluare; acuratețe a etichetelor de sentiment > 85% și 0 discrepanțe factuale majore. |
| O3 | Adăugarea persistenței pe backend (bază de date relațională) pentru portofolii, istoric de analize și preferințe utilizator. | Stocarea exclusivă în `localStorage` este volatilă și împiedică analiza pe termen lung a istoricului sau alertele programate. | Endpoint-uri CRUD funcționale pentru portofoliu conectate la bază de date (ex. SQLite / PostgreSQL) verificate prin teste automate. |

**Ce nu facem:**

- Nu dezvoltăm execuție directă de tranzacții bursiere / integrare cu brokeri (scopul rămâne informativ și analitic).
- Nu antrenăm un model propriu de la zero și nu facem fine-tuning pe LLM (folosim prompting structurat și agenți specializați peste modele existente).
- Nu acoperim instrumente financiare complexe (derivate, opțiuni, crypto nelichid); ne limităm la acțiuni listate (US equities).
- Nu procesăm plăți reale: nu integrăm procesatori de plăți (Stripe etc.) și nu stocăm date de card.

**Livrabil suplimentar (în afara O1–O3):** modulul de profil și abonamente **simulate** (planuri Free / Normal / Pro / Ultra, cotă lunară de analize, facturi demo), persistat în SQLite (`ProfileRepository`, `endpoints/profile.py`, `Billing.jsx`).

- *De ce:* extinde O3 (preferințele utilizatorului persistate pe backend) și limitează consumul de tokeni OpenAI printr-o cotă lunară de analize (riscul R1).
- *Limite:* plata este exclusiv demonstrativă: nu se trimite nicio cerere către un procesator, se rețin doar un brand de card și 4 cifre introduse de utilizator, iar UI-ul marchează explicit tot modulul drept simulat.
- *Trasabilitate:* cerința C6 (secțiunea 7), verificată de `backend/tests/api/test_profile_and_billing.py` și `frontend/src/pages/__tests__/LandingBillingAndProfile.test.jsx`.

## 3. Stakeholderii

<!-- Nu doar utilizatorii (personas de la MDS): oricine e afectat de sistem. -->

| Cine | Ce vrea de la sistem | Cum aflăm ce vrea (interviu, observație, scenariu, repo) |
|---|---|---|
| **Investitori individuali de retail (utilizatori finali)** | Sinteză clară și rapidă a știrilor, semnale vizibile fără jargon complex, transparență privind motivele recomandării Buy/Hold/Sell. | Scenarii de utilizare, interviuri scurte cu investitori amatori, feedback pe prototipul de interfață. |
| **Echipa de dezvoltare (noi)** | Arhitectură decuplată, execuție rapidă a testelor fără consum mare de tokeni la fiecare commit, mentenanță ușoară a agenților. | Analiza repo-ului, code review pe PR-uri, monitorizarea timpului de rulare a pipeline-ului de CI. |
| **Evaluatorii academici (profesori / asistenți: Rareș, Petru)** | Aplicarea corectă a practicilor de inginerie software: trasabilitate cerințe-teste, evaluare măsurabilă a componentelor AI, decizii arhitecturale argumentate. | Cerințele cursului, fișa de evaluare a proiectului, discuțiile și feedback-ul direct de la ateliere. |
| **Furnizorii externi de API (OpenAI, Alpha Vantage)** | Încadrarea în cotele de consum de API, evitarea abuzurilor prin polling agresiv, respectarea termenilor de utilizare. | Documentația oficială a API-urilor, monitorizarea codurilor de eroare HTTP 429 și a consumului de tokeni/credite. |

## 4. Resursele noastre

<!-- Realist, nu optimist. O tehnologie pe care nu o știe nimeni din echipă primește automat risc 9 (secțiunea 6). -->

| Resursă | Ce avem, realist | Ce ne lipsește |
|---|---|---|
| **Oameni** <br><sub>membri, ore pe săptămână fiecare, cine lipsește când</sub> | 4 membri; alocare de ~6–8 ore/săptămână/membru; disponibilitate stabilă, cu perioade mai aglomerate în timpul colocviilor/testelor din semestru. | Ferestre orare comune reduse în timpul zilei pentru ședințe sincron lungi. |
| **Cunoștințe** <br><sub>ce stăpânim, ce ar fi prima dată</sub> | Stăpânim: Python, FastAPI, React, REST, git, testare cu pytest, integrare OpenAI API. | Ar fi prima dată: metrici avansate de evaluare a fidelității LLM (faithfulness/grounding) și configurare de baze de date cu migrații în mediul existent. |
| **Tehnice** <br><sub>stack, medii, CI, hosting, servicii externe</sub> | Stack definit: FastAPI (Python 3.11+), React + Tailwind, GitHub Actions CI funcțional, librării yfinance/pydantic. | Mediu de deployment cloud permanent cu domeniu public (rulăm momentan local); conturi plătite de date bursiere în timp real. |
| **Financiare** <br><sub>buget (și dacă e 0 lei, spunem)</sub> | Buget: 0 lei. Ne bazăm exclusiv pe credite gratuite OpenAI existente și API-uri cu acces public/free tier. | Buget pentru API-uri financiare profesionale (ex: Polygon.io complet) sau infrastructură de cloud dedicată. |
| **Acces la AI** <br><sub>modele, planuri, cine le are, limite; ce date nu avem voie să punem în model</sub> | Acces prin API key la OpenAI GPT-4o-mini; asistenți de dezvoltare (Antigravity, Claude Code, GitHub Copilot). | Fără acces la conturi cu tier enterprise; este interzisă introducerea de date confidențiale, chei private sau date personale în prompt-uri. |

## 5. Fezabilitate

<!-- După Sommerville, Software Engineering, ed. 10, p. 104, adaptat.
     Un „nu” sau „nu știm” e un subiect bun pentru atelier. -->

| Întrebare | Da / Nu / Nu știm | De ce |
|---|---|---|
| Contribuie direcția la ce vor stakeholderii de la secțiunea 3? | Da | Rezolvă blocajele majore ale utilizatorilor (erorile API, persistența) și răspunde cerințelor de calitate inginerească și evaluare riguroasă cerute de profesori. |
| Se poate face până la final de semestru, cu resursele de la secțiunea 4? | Da | Cele 3 obiective sunt calibrate pe baza infrastructurii deja funcționale (FastAPI + React + CI existent) și nu necesită tehnologii necunoscute sau bugete suplimentare. |
| Se integrează cu ce există deja în sistem și în jurul lui? | Da | Păstrăm arhitectura modulară pe agenți și endpoint-urile curente; persistența și caching-ul se adaugă ca servicii interne decuplate. |

## 6. Primele cinci riscuri

<!-- Tip: estimation / organizational / people / requirements / technology / tools.
     Impact și probabilitate de la 1 la 3; scor = impact × probabilitate (1–2 mic, 3–4 mediu, 6–9 mare).
     Strategie: avoid / minimize / contingency. -->

| # | Risc | Tip | Impact | Prob. | Scor | Strategie |
|---|---|---|---|---|---|---|
| R1 | Depășirea cotelor gratuite / blocaj prin rate limit (HTTP 429) la OpenAI sau Alpha Vantage | technology | 3 | 3 | 9 | minimize: Caching pe disc al articolelor/răspunsurilor, mock-uri izolate în CI/teste, fallback automat pe surse alternative. |
| R2 | Halucinații ale agentului LLM sau interpretare eronată a sentimentului știrilor | requirements | 3 | 2 | 6 | minimize: Schema strictă Pydantic, instrucțiuni de grounding în prompt bazate doar pe faptele din știri, logică deterministică de recomandare. |
| R3 | Sincronizare redusă a echipei în perioadele de vârf academic (parțiale/proiecte paralele) | people | 2 | 3 | 6 | avoid: Modularizare clară a codului, comunicare asincronă pe GitHub issues și PR-uri, sprinturi scurte cu obiective bine delimitate. |
| R4 | Schimbări neanunțate în endpoint-urile neoficiale Yahoo Finance (`yfinance`) | tools | 2 | 2 | 4 | minimize: Versiuni fixate (`pinned`) în `requirements.txt`, teste de integrare periodice și tratarea robustă a erorilor de rețea. |
| R5 | Dificultate în crearea unui set de benchmark realist și suficient de variat pentru evaluarea LLM | estimation | 2 | 2 | 4 | contingency: Construirea progresivă a unui set propriu de ~40-50 știri reale etichetate manual de echipă pentru validare în CI. |

## 7. Cerințele candidate (după S4)

<!-- Între 5 și 10. Cerințele stau în repo, lângă cod și lângă testele care le verifică (cursul 3).
     Prioritate: must / should / could / won't (won't = nu de data asta).
     Tip: funcțională (F) sau nefuncțională: product / organizational / external (Sommerville, Fig. 4.3).
     Sursa: stakeholderul, issue-ul, codul sau testul din care vine, și cine a confirmat-o (o cerință extrasă din cod nu e confirmată de cod).
     De ce: rationale, ca să știți pe cine întrebați când se schimbă.
     Cum verificăm: un test, sau o măsură cu prag. „Să fie rapid” nu e cerință; „harta se încarcă în sub 2 s pentru 95% din cereri” este. -->

| # | Cerința | Prioritate | Tip | Sursa · confirmată de | De ce (rationale) | Cum verificăm |
|---|---|---|---|---|---|---|
| C1 | Sistemul trebuie să returneze rezumatul știrilor și sentimentul analizat conform schemei JSON stricte în sub 5 secunde pentru 90% din cereri cu articole pre-extrase. | must | product (NF) | US3, US4 · confirmată de echipă | Latența acceptabilă pentru interfața utilizator și prevenirea erorilor de parsare în frontend. | Test de integrare în pytest cu prag de timp și validare schemă JSON. |
| C2 | În cazul primirii unui răspuns HTTP 429 sau eroare de conexiune de la furnizorul primar de știri, backend-ul trebuie să apeleze automat provider-ul alternativ fără a propaga excepția către client. | must | product (NF) | R1 · confirmată de echipă | Asigură disponibilitatea serviciului chiar și în condițiile restricțiilor de API gratuit. | Test unitar cu provider simulat eronat și verificare fallback pe sursa secundară. |
| C3 | Pipeline-ul CI trebuie să execute suita de evaluare pe cazurile de test și să respingă build-ul dacă acuratețea etichetelor de sentiment scade sub 80%. | should | organizational (NF) | US12 · confirmată de echipă | Previne regresia calității analizei LLM la modificarea prompturilor sau a modelelor. | Job-ul `Backend Evaluation Tests` din `.github/workflows/ci.yml` rulează la fiecare push cu un client determinist (`BenchmarkLLMClient`): validează logica de evaluare și pragul de 80%, **nu** calitatea modelului real. Calitatea modelului se verifică manual cu workflow-ul `Live Benchmark` (`.github/workflows/live-benchmark.yml`, `workflow_dispatch`, secretul `OPENAI_API_KEY`), care pică sub același prag. |
| C4 | Sistemul trebuie să permită selectarea profilului de risc (Conservative, Balanced, Aggressive) și să reflecte această preferință în ponderile analizei de sentiment și recomandare. | should | product (F) | US14 · confirmată de echipă | Utilizatorii cu aversiune diferită la risc au nevoie de perspective de investiții adaptate profilului lor. | Teste de evaluare din `test_risk_profile_evaluation.py`. |
| C5 | Interfața grafică trebuie să afișeze corelat graficul istoric de preț cu markeri pentru data fiecărei știri analizate și sentimentul corespunzător. | could | product (F) | US13 · confirmată de echipă | Oferă utilizatorului context vizual direct între evenimentele media și mișcările prețului acțiunii. | Teste automate/manuale pe componenta `StockChart.jsx`. |
| C6 | Sistemul trebuie să limiteze numărul de analize AI pe lună în funcție de planul de abonament simulat și să refuze o analiză nouă când cota e epuizată, fără a efectua plăți reale. | could | product (F) | R1, O3 · confirmată de echipă | Controlează costul apelurilor OpenAI și demonstrează persistența preferințelor pe backend; plata rămâne demonstrativă. | `test_profile_and_billing.py` (cotă, reset lunar, upgrade de plan) și `LandingBillingAndProfile.test.jsx`. |

## 8. Primele trei architecture characteristics (dacă ajungeți până aici)

<!-- Doar trei: cele fără de care sistemul nu reușește (Richards & Ford, cap. 4–5; vezi Vasa).
     Fiecare cu cerința (C1…) sau domain concern-ul din care vine. Cele implicite contează: nu le scrie nimeni, dar le știți din domeniu
     (de exemplu, toată lumea se înscrie în ultimele 10 minute). -->

| # | Architecture characteristic | Din ce cerință sau domain concern vine | Explicită / implicită |
|---|---|---|---|
| A1 | **Robustness / Fault tolerance** (reziliență la dependențe externe) | Cerința C2, dependența critică de API-uri terțe (OpenAI, Alpha Vantage, Yahoo Finance) supuse la rate-limits și căderi de rețea. | Implicită |
| A2 | **Testability** (testabilitate modulară) | Cerința C3, necesitatea de a verifica automat și separat logica deterministă vs componentele stocastice AI fără apeluri costisitoare de rețea în CI. | Explicită |
| A3 | **Responsiveness** (timp de răspuns adecvat) | Cerința C1, fluxul de analiză bursieră cere livrarea rezultatelor în câteva secunde pentru a susține o experiență interactivă în terminal. | Implicită |

## 9. Întrebări pentru atelier

<!-- Ce nu ați putut decide singuri. -->

- Care este nivelul optim de sofisticare recomandat pentru suita de evaluare a agenților AI (este suficient un benchmark extins pe fixtures reale cu metrici clasice precum MAE și acuratețe, sau se recomandă utilizarea unui evaluator secundar de tip LLM-as-a-judge)?
- Având în vedere riscul ridicat de rate limiting pe API-urile financiare gratuite în timpul prezentărilor/testelor, este recomandată introducerea unui layer de cache persistent (bază de date/fișiere) care să reia automat date preînregistrate?
- Cât de mult accent este recomandat să punem în continuare pe funcționalități full-stack adiționale (ex: persistență cu utilizatori/autentificare în backend) versus rafinarea rigurozității inginerești pe agenții AI existenți (prompt tuning, guardrails, evaluare extinsă)?
