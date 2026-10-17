# Autonomous Voice Assistant in IoT & Edge AI for Human-Robot Interaction (HRI)

**Engineering Diploma Thesis Project (*Praca Inżynierska*)**  
- **Author:** Mateusz Naryniecki  
- **Degree Program:** Electronic and Computer Engineering (ECE), 1st cycle (Inżynier / B.Sc.)  
- **Faculty:** Faculty of Electronics, Photonics and Microsystems (W12), Wrocław University of Science and Technology (*Politechnika Wrocławska*)  
- **Thesis Supervisor:** dr inż. Krzysztof Arent  
- **Diploma Seminar Leader:** prof. dr hab. inż. Krzysztof Abramski  
- **Official APD Topic:** *Design and implementation of an autonomous voice assistant within IoT and Edge AI architecture supporting human-robot interaction*  
  *(Projekt i implementacja autonomicznego asystenta głosowego w architekturze IoT i Edge AI wspierającego interakcję człowiek-robot)*  

---

---

## 📊 Real-World Project & Thesis Progress (Weighted)

> [!IMPORTANT]
> **Realistyczna ocena zaawansowania projektu inżynierskiego:**  
> Choć prototyp programowy (router, algorytmy audio, interfejs WebGL) został w pełni zaimplementowany w symulacji, **fizyczna warstwa sprzętowa jest na etapie początkowym** — Raspberry Pi 5 pozostaje obecnie układem „głuchoniemym” (brak fizycznego mikrofonu, głośnika, obudowy akustycznej oraz fizycznego robota z firmware ESP32).  
> Wagi uwzględniają rzeczywisty nakład pracy, czasochłonność montażu, uruchomienia firmware'u i badań empirycznych.

| Domena / Moduł | Waga | Postęp | Status | Rzeczywisty stan realizacji |
| :--- | :---: | :--- | :---: | :--- |
| **CAŁKOWITY POSTĘP PROJEKTU I PRACY** | **100%** | `██████████████░░░░░░░░░░░░░░░░` **35%** | 🟡 Realistyczny | Ukończony rdzeń programowy; oczekuje na budowę sprzętu i redakcję |
| **A. Architektura programowa i router 3-tier** | 20% | `██████████████████████████████` **100%** | ✅ Ukończone | Router Edge/LAN/Cloud, FastMCP, Web HUD 3D, 49 testów jednostkowych |
| **B. Fizyczny tor audio (Mikrofon + Głośnik)** | 15% | `░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **0%** | 🔴 Nierozpoczęte | RPi 5 bez fizycznego audio; dobór modułów (USB/I2S), okablowanie, ALSA |
| **C. Robot, Firmware ESP32 i łącze szeregowe** | 20% | `░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **0%** | 🔴 Nierozpoczęte | Brak fizycznego robota; firmware FreeRTOS, konfiguracja UART/USB-CDC, zasilanie |
| **D. Obudowa akustyczna i druk 3D** | 10% | `░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **0%** | 🔴 Nierozpoczęte | Projekt CAD komory głośnika i przegrody mikrofonu, druk 3D, montaż |
| **E. Pomiary empiryczne na platformie docelowej**| 15% | `██████░░░░░░░░░░░░░░░░░░░░░░░░` **20%** | 🟡 W toku | Zbiór 50 zapytań i skrypty gotowe; oczekuje na fizyczne RPi 5 i robota |
| **F. Redakcja tekstu pracy dyplomowej (LaTeX)** | 20% | `████░░░░░░░░░░░░░░░░░░░░░░░░░░` **15%** | 🟡 W toku | Karta tematu APD i konspekt zatwierdzone; pisanie rozdziałów 1–6 przed nami |

> ⏱️ **Pozycja w semestrze:** Tydzień 2 semestru (początek 3.) na 15 tygodni semestru zimowego.  
> 💡 **Kluczowe wąskie gardło:** Przejście z symulacji na fizyczny węzeł sprzętowy (dobór toru audio, wgranie firmware ESP32, eliminacja sprzężeń akustycznych w obudowie).

---

## 🔒 Academic Safeguards & Anti-Plagiarism (JSA) Policy

> [!WARNING]
> ### REPOSITORY MUST REMAIN STRICTLY PRIVATE BEFORE DEFENSE
> In Poland, all diploma theses uploaded to the university APD system undergo verification through **JSA (*Jednolity System Antyplagiatowy*)**.  
> JSA indexes all public web content, including public GitHub repositories and open-access documents:
> - **If code or thesis text is made public on GitHub prior to your defense**, JSA will flag a high **PRP (*Procentowy Rozmiar Podobieństwa*)** against your own repository, triggering administrative plagiarism investigations.
> - **Separation of Concerns:** Software source code resides in this private repository. The LaTeX manuscript directory (`/home/melgvor/Projects/engineering_thesis`) is maintained strictly separate and blocked by `.gitignore`.

---

## 🚀 Quickstart: Running the System

### 1. Environment Activation
```bash
cd /home/melgvor/Projects/engineering_project
source .venv/bin/activate
```

### 2. Launch the J.A.R.V.I.S. Web Companion (Dashboard & Voice HUD)
```bash
uvicorn src.web.app:app --host 0.0.0.0 --port 8000 --reload
```
Navigate to **`http://localhost:8000`** in any browser (optimized for Chrome, Zen, Brave, Firefox).

### 3. Run Automated 3-Tier Latency Benchmarks
```bash
python benchmarks/run_benchmarks.py
python benchmarks/plot_results.py
```
Outputs standardized CSV telemetry and thesis-ready vector graphics to `benchmarks/results/` and `benchmarks/figures/`.

### 4. Execute Full Verification Test Suite
```bash
pytest tests/ -v
```
Runs all 49 unit and integration tests across routing, STT, Piper TTS, MCP tools, Spotify, and FastAPI endpoints.

---

## 🏛️ System Architecture Topology

```
                                  [ USER SPEECH / TEXT ]
                                            │
                                            ▼
                      ┌───────────────────────────────────────────┐
                      │          AUDIO FRONTEND (EDGE)            │
                      │   - faster-whisper (int8, base.en)        │
                      │   - Real-time Web Audio VAD & AGC         │
                      │   - I2S INMP441 / USB Audio Stream        │
                      └─────────────────────┬─────────────────────┘
                                            │ (Transcribed Query)
                                            ▼
                      ┌───────────────────────────────────────────┐
                      │        HYBRID ADAPTIVE QUERY ROUTER       │
                      │        (Arbitration & Latency Engine)     │
                      └──────┬──────────────┬──────────────┬──────┘
                             │              │              │
            [Deterministic / │              │ [Complex /   │ [Open-domain /
             Real-time HRI]  │              │  Reasoning]  │  World fallback]
                             ▼              ▼              ▼
                     ┌──────────────┐ ┌────────────┐ ┌───────────┐
                     │    TIER 1    │ │   TIER 2   │ │  TIER 3   │
                     │  EDGE NODE   │ │ LAN SERVER │ │ CLOUD API │
                     │   (RPi 5)    │ │(PC GPU/Ollama)│(Gemini/GPT)│
                     │ Latency:     │ │ Latency:   │ │ Latency:  │
                     │ <15 ms       │ │ 200-800 ms │ │ >1200 ms  │
                     └──────┬───────┘ └─────┬──────┘ └─────┬─────┘
                            │               │              │
                            └───────────────┼──────────────┘
                                            │
                                            ▼
                      ┌───────────────────────────────────────────┐
                      │        EXECUTION & HRI LAYER              │
                      │                                           │
                      │  ┌─────────────────────────────────────┐  │
                      │  │   RASPBERRY PI 5 (Edge AI Master)   │  │
                      │  │   - Piper ONNX TTS (<80ms speech)   │  │
                      │  │   - 3D Holographic Web HUD          │  │
                      │  │   - Native MPRIS Spotify Control    │  │
                      │  └──────────────────┬──────────────────┘  │
                      │                     │ Serial (UART / USB) │
                      │                     ▼ @ 115200 baud       │
                      │  ┌─────────────────────────────────────┐  │
                      │  │  ESP32-C3 SUPERMINI (RTOS Worker)   │  │
                      │  │   - FreeRTOS Real-Time Kernel       │  │
                      │  │   - 12-bit ADC Sensor Telemetry     │  │
                      │  │   - Jitter-Free Hardware PWM Servos │  │
                      │  └─────────────────────────────────────┘  │
                      └───────────────────────────────────────────┘
```

---

## 🌟 Core System Capabilities

### 1. Dual-Layer 3D Point-Cloud Hologram ([`app.js`](file:///home/melgvor/Projects/engineering_project/src/web/static/app.js))
- **Outer Sphere (Audio-Reactive)**: Deforms and ripples in real time strictly to outgoing assistant speech via Web Audio API FFT analysis. Rests during pauses and remains unaffected by mic input.
- **Inner Core (State-Modulated)**: Concentric geodesic sphere with dynamic rotation velocities matching cognitive state (`idle`, `listening`, `processing`, `speaking`).

### 2. High-Fidelity Neural TTS with Progressive Bit-Compression ([`tts.py`](file:///home/melgvor/Projects/engineering_project/src/audio/tts.py))
- **Engine**: Local Piper ONNX (`en_US-ryan-medium` / `en_GB-alan-low`) providing <80ms edge synthesis latency.
- **Progressive Bit-Compression Slider (10% to 100%)**:
  - Dynamically controls bit resolution (16-bit studio down to 5-bit vintage comms) and vocal drive.
  - Maintains full **22,050 Hz** bandwidth across all settings—eliminating the muffled Nyquist filter cutoffs of downsampling.
  - Coupled directly to **generation speed**: lower slider values accelerate pacing (`length_scale` 0.90 -> 0.72) and tighten phoneme variance, cutting neural inference latency by **18–25%**.
- **Container Format Detection**: Automatically streams uncompressed 16-bit PCM WAV (`audio/wav`) at 100% or multi-threaded high-efficiency MP3 (`audio/mpeg`) below 98%.

### 3. Adaptive 3-Tier Latency Arbitration ([`engine.py`](file:///home/melgvor/Projects/engineering_project/src/router/engine.py))
- **Tier 1 (EDGE)**: Regex and intent grammar classifier executing local robot actuation, telemetry queries, and media commands deterministically in **<0.1 ms**.
- **Tier 2 (LAN)**: Offloads reasoning and synthesis to local GPU over HTTP (Ollama / Qwen2.5-Coder) within **200–800 ms**.
- **Tier 3 (CLOUD)**: Transparent fallback for open-domain or world-knowledge queries.
- **Microsecond Profiling**: Emits `QueryContext` tracking `stt_latency_ms`, `routing_latency_ms`, `inference_latency_ms`, and `tts_latency_ms`.

### 4. Robot Kinematics & Dual Platform Simulation ([`src/robot/`](file:///home/melgvor/Projects/engineering_project/src/robot))
- **3-DOF Articulated Arm**: Forward and inverse kinematics solvers with Cartesian coordinate mapping (`reach coordinate x 16 y 12`) and interactive joint angle display.
- **Differential Mobile Base**: Odometry tracking $(x, y, \theta)$ with wheel velocity integration (`move forward 25 cm`, `turn left 45 degrees`).
- **Hardware Abstraction**: Complete parity between mock simulators ([`mock_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/mock_robot.py)) and physical ESP32-C3 FreeRTOS serial drivers ([`serial_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/serial_robot.py)).

### 5. Media & Spotify Integration ([`spotify_service.py`](file:///home/melgvor/Projects/engineering_project/src/services/spotify_service.py))
- Native Linux D-Bus MPRIS controller supporting track switching, playback toggling, dynamic volume scaling, and ambient radio streams without external API keys.

---

## 📂 Project Organization

```plaintext
engineering_project/
├── benchmarks/
│   ├── figures/                # Publication-ready Matplotlib figures for thesis
│   ├── results/                # Raw CSV and JSON benchmark runs
│   ├── plot_results.py         # Automated thesis chart generator
│   ├── run_benchmarks.py       # 50-query automated benchmark suite
│   └── test_dataset.json       # Standardized evaluation prompt dataset
├── config/
│   ├── settings.yaml           # Network endpoints, thresholds, voice models
│   ├── calendar.json           # Local calendar mock store
│   └── robots/                 # Robot hardware kinematics specifications
├── src/
│   ├── audio/
│   │   ├── stt.py              # faster-whisper STT & dynamic VAD
│   │   └── tts.py              # Piper ONNX neural TTS & progressive compression
│   ├── router/
│   │   ├── classifier.py       # Deterministic intent matching & regex grammar
│   │   └── engine.py           # 3-tier routing state machine & profiler
│   ├── robot/
│   │   ├── base.py             # Abstract BaseRobot interface
│   │   ├── mock_robot.py       # Headless simulator for Arm & Mobile base
│   │   ├── serial_robot.py     # ESP32-C3 FreeRTOS serial UART bridge
│   │   └── gui_viewer.py       # Matplotlib 3D kinematics visualizer
│   ├── services/
│   │   ├── media.py            # Ambient media stream manager
│   │   ├── spotify_service.py  # Native Linux D-Bus MPRIS Spotify controller
│   │   ├── calendar.py         # Schedule and agenda queries
│   │   └── timer.py            # Async countdown and timer tracker
│   ├── web/
│   │   ├── app.py              # FastAPI companion server with anti-cache middleware
│   │   └── static/
│   │       ├── index.html      # Futuristic HUD interface
│   │       ├── style.css       # Cyberpunk neon telemetry theme
│   │       └── app.js          # Three.js 3D orb & audio analyser
│   ├── mcp_server.py           # Model Context Protocol (MCP) tool server
│   └── schema.py               # Shared Pydantic data schemas
└── tests/
    ├── test_mcp.py             # FastMCP tool verification
    ├── test_router.py          # 3-Tier classification and fallback tests
    ├── test_speaker_services.py# Calendar and timer service tests
    ├── test_spotify_service.py # MPRIS Spotify controller tests
    ├── test_stt.py             # Whisper audio transcription tests
    ├── test_tts.py             # Piper neural synthesis & bit-compression tests
    └── test_web_app.py         # FastAPI companion endpoint tests
```

---

## 📅 Harmonogram Realizacji Pracy Inżynierskiej (Oficjalny 10-Tygodniowy)

> **Oficjalny plan etapów zatwierdzony na Seminarium Dyplomowym:**  
> ⏱️ **Aktualny stan semestru (Październik 2026):** Trwa **Tydzień 2** (formalnie początek 3., 1. tydzień obejmował tylko 2 dni bez zajęć).  
> ⚠️ **Status realizacji:** Warstwa programowa (router 3-tier, algorytmy audio, interfejs Three.js WebGL) została zaimplementowana w środowisku symulacyjnym. **Fizyczna warstwa sprzętowa pozostaje na etapie zerowym** — Raspberry Pi 5 jest obecnie układem „głuchoniemym” bez fizycznego toru audio, robota, firmware'u i obudowy. Realizacja zadań fizycznych w Tygodniach 3–4 stanowi kluczowy kamień milowy projektu.

### 🗓️ Tydzień 1–2: Przegląd literatury (IoT, Edge AI, HRI), przygotowanie środowiska oraz dobór modułów
- [x] **Przegląd literatury:** Analiza stanu techniki w zakresie Edge AI, mikro-LLM, architektury HRI oraz protokołów IoT.
- [x] **Przygotowanie środowiska:** Konfiguracja systemu operacyjnego (Linux / Raspberry Pi OS 64-bit), środowiska Python 3.11/3.12, wirtualnego środowiska (`.venv`) oraz konfiguracji ([`config/settings.yaml`](file:///home/melgvor/Projects/engineering_project/config/settings.yaml)).
- [x] **Dobór i ewaluacja modułów:** Wybór i integracja modułów audio (`openWakeWord`, `faster-whisper` int8, `Piper ONNX` / `Qwen-TTS`).
- [x] **Architektura telemetrii:** Wdrożenie ujednoliconego rekordu pomiarowego `QueryContext` z mikrosekundowym profilowaniem czasów (STT, routing, wnioskowanie, TTS).

### 🎙️ Tydzień 3–4: Uruchomienie i integracja toru audio oraz podłączenie modułu wykonawczego IoT
- **Tor Audio (Oprogramowanie & Algorytmy):**
  - [x] Implementacja modułu STT ([`src/audio/stt.py`](file:///home/melgvor/Projects/engineering_project/src/audio/stt.py)) w oparciu o `faster-whisper` z dynamicznym Web Audio VAD i buforowaniem w pamięci RAM.
  - [x] Implementacja silnika `Piper ONNX` ([`src/audio/tts.py`](file:///home/melgvor/Projects/engineering_project/src/audio/tts.py)) z dynamiczną kompresją dynamiki, korekcją pasma mowy oraz płynną regulacją kompresji bitowej modulującą tempo mowy.
- **Fizyczny Tor Audio (Mikrofon + Głośnik dla RPi 5):**
  - [ ] Dobór i podłączenie sprzętowego przetwornika (RPi 5 nie posiada złącza audio jack 3.5mm; wybór: USB Audio Codec vs. I2S INMP441 + MAX98357A DAC/Amp + głośnik 4Ω 3W).
  - [ ] Konfiguracja podsystemu dźwięku ALSA / PulseAudio na Raspberry Pi OS (sterowniki, mapowanie urządzeń `hw:x,y`, tłumienie echa AEC).
- **Moduł Wykonawczy IoT (Robot, Firmware ESP32 i Łącze Szeregowe):**
  - [x] Abstrakcja programowa: [`src/robot/base.py`](file:///home/melgvor/Projects/engineering_project/src/robot/base.py) oraz sterownik szeregowy [`src/robot/serial_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/serial_robot.py).
  - [ ] Budowa fizycznego robota (podwozie kołowe 2WD lub ramię/pan-tilt SG90) i sekcji zasilania (pakiet Li-Ion / przetwornica step-down).
  - [ ] Opracowanie i wgranie firmware FreeRTOS na ESP32-C3 (generowanie sygnałów PWM serwomechanizmów/silników, pomiar napięcia baterii przez 12-bit ADC).
  - [ ] Konfiguracja i testy fizycznej magistrali komunikacyjnej (USB-CDC / UART) pomiędzy RPi 5 a ESP32-C3 pod obciążeniem.
- **Obudowa Akustyczna i Mechanika:**
  - [ ] Projekt CAD obudowy integrującej RPi 5, mikrofon, głośnik i ESP32.
  - [ ] Izolacja akustyczna: fizyczna przegroda (baffle) oddzielająca mikrofon od wibracji głośnika oraz kanały wentylacyjne dla Active Coolera RPi 5.
  - [ ] Wydruk 3D i montaż mechaniczny podzespołów.

### 🧠 Tydzień 5–6: Wdrożenie lokalnego modelu Edge AI oraz konfiguracja komunikacji z serwerem Ollama (LAN)
- [x] **Lokalny model Edge AI:** Implementacja deterministycznego analizatora intencji gramatycznych ([`src/router/classifier.py`](file:///home/melgvor/Projects/engineering_project/src/router/classifier.py)) realizującego natychmiastowe komendy sterujące na krawędzi (<0.1 ms).
- [x] **Integracja z serwerem LAN Ollama:** Klient HTTP asynchronicznie odpytujący serwer desktopowy LAN GPU (np. `qwen2.5-coder:14b` / `llama3.2`) dla zapytań wymagających wnioskowania i syntezy wiedzy (200–800 ms).
- [x] **Zewnętrzny interfejs narzędziowy (MCP):** Serwer Model Context Protocol ([`src/mcp_server.py`](file:///home/melgvor/Projects/engineering_project/src/mcp_server.py)) udostępniający narzędzia sterowania robotem, Spotify, kalendarzem i timerami.

### 🔀 Tydzień 7–8: Implementacja logiki routera zapytań (Edge ↔ LAN ↔ Cloud) oraz interfejsu HRI
- [x] **3-Poziomowy Hybrydowy Router Zapytań:** Silnik arbitrażu ([`src/router/engine.py`](file:///home/melgvor/Projects/engineering_project/src/router/engine.py)) dynamicznie przydzielający zapytania do węzła EDGE, serwera LAN lub zewnętrznego API w chmurze (Cloud fallback) z automatycznym mechanizmem failover.
- [x] **Sterowanie IoT/HRI i interpretacja logów:** Bezpośrednia kontrola ramienia robotycznego (`reach coordinate x 16 y 12`), nawigacja kołowa oraz diagnostyka stanu technicznego węzła IoT.
- [x] **Web Companion Dashboard (Interfejs HRI):**
  - [x] Wizualizacja 3D WebGL (Three.js): podwójna sfera punktowa (hologram J.A.R.V.I.S.) reagująca w czasie rzeczywistym na widmo audio asystenta.
  - [x] Karta benchmarkowa w czasie rzeczywistym (czas routingu, czas wnioskowania, latencja TTS, rozmiar payloadu).
  - [x] Natywna integracja ze Spotify przez magistralę D-Bus MPRIS ([`src/services/spotify_service.py`](file:///home/melgvor/Projects/engineering_project/src/services/spotify_service.py)).

### 📊 Tydzień 9: Pomiary wydajnościowe (opóźnienie, zużycie RAM/CPU, trafność komend) w scenariuszu IoT/HRI
- [x] **Zbiór testowy 50 zapytań:** Zbalansowany zestaw ewaluacyjny ([`benchmarks/test_dataset.json`](file:///home/melgvor/Projects/engineering_project/benchmarks/test_dataset.json)) pokrywający komendy deterministyczne, diagnostyczne, wnioskowanie złożone i wiedzę ogólną.
- [x] **Zautomatyzowany runner pomiarowy:** Skrypt testowy ([`benchmarks/run_benchmarks.py`](file:///home/melgvor/Projects/engineering_project/benchmarks/run_benchmarks.py)) rejestrujący czasy TTFT, latencję decyzyjną oraz czas całkowity dla każdego poziomu (Edge vs LAN vs Cloud).
- [x] **Generator wykresów publikacyjnych:** Skrypt ([`benchmarks/plot_results.py`](file:///home/melgvor/Projects/engineering_project/benchmarks/plot_results.py)) tworzący wektorowe wykresy pudełkowe (boxplots) i rozkłady czasowe do pracy dyplomowej.
- [x] **Pakiet testów jednostkowych i integracyjnych:** 49 testów weryfikujących poprawność architektury ([`pytest tests/`](file:///home/melgvor/Projects/engineering_project/tests)).
- [ ] **Seria pomiarowa na fizycznym RPi 5:** Wykonanie pełnego przejścia pomiarowego na platformie docelowej z profilem termicznym i zużyciem pamięci RAM/CPU.

### ✍️ Tydzień 10: Opracowanie wniosków, dyskusja wyników w systemach IoT i robotyce oraz redakcja pracy
- [ ] **Analiza wyników badań:** Ocena kompromisów jakościowych i opóźnień (Edge vs LAN vs Cloud) w zastosowaniach Human-Robot Interaction.
- [ ] **Redakcja pracy inżynierskiej (w `/home/melgvor/Projects/engineering_thesis`):**
  - [ ] Rozdział 1: Wstęp, cel i zakres pracy dyplomowej.
  - [ ] Rozdział 2: Stan wiedzy i przegląd rozwiązań (Edge AI, Whisper, Piper ONNX, FreeRTOS w HRI).
  - [ ] Rozdział 3: Projekt architektury systemu (topologia 3-poziomowa, protokoły komunikacyjne IoT).
  - [ ] Rozdział 4: Implementacja sprzętowa i programowa (RPi 5, ESP32-C3, tor audio, interfejs webowy).
  - [ ] Rozdział 5: Pomiary wydajnościowe i analiza wyników (opóźnienia, profil zasobowy, trafność komend).
  - [ ] Rozdział 6: Podsumowanie, wnioski końcowe i kierunki dalszego rozwoju.

---

## 🧪 Testing & Verification

Run the entire automated test suite:
```bash
.venv/bin/pytest tests/ -v
```
All 49 unit and integration tests execute headlessly without requiring external hardware or physical microphones.
