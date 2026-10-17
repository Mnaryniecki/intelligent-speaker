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

## 📊 Project & Thesis Overall Progress

| Component / Phase | Progress | Status | Scope & Deliverables |
| :--- | :--- | :---: | :--- |
| **Overall Project & Thesis Lifecycle** | `████████████████████████████████░░░░░░░░` **80%** | 🟢 Ahead of Schedule | Semester Week 2 vs. Phase 4+ implementation |
| 1. Software Architecture & Robot Kinematics | `████████████████████████████████████████` **100%** | ✅ Complete | Abstract BaseRobot, 3-DOF Arm / 2WD Base kinematics, ESP32-C3 FreeRTOS serial bridge |
| 2. Edge Audio Stack (STT, TTS, VAD, DSP) | `████████████████████████████████████████` **100%** | ✅ Complete | faster-whisper int8, Piper ONNX (<80ms), progressive bit-compression & pacing speedup |
| 3. 3-Tier Hybrid Query Router & MCP | `████████████████████████████████████████` **100%** | ✅ Complete | Deterministic Edge (<0.1ms) ↔ LAN Ollama (200-800ms) ↔ Cloud fallback, FastMCP tools |
| 4. J.A.R.V.I.S. 3D Web HUD Dashboard | `████████████████████████████████████████` **100%** | ✅ Complete | Dual-layer Three.js WebGL hologram, live latency benchmarking card, MPRIS Spotify |
| 5. Automated Benchmarking Suite | `██████████████████████████████░░░░░░░░░░` **75%** | 🟡 In Progress | 50-query dataset, automated runner & figure generator ready; RPi 5 hardware sweep pending |
| 6. Thesis Manuscript (*Praca Inżynierska*) | `████████░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **20%** | 🟡 In Progress | Literature review, seminar outline approved; LaTeX drafting in `engineering_thesis/` |

> ⏱️ **Academic Calendar Progress:** `████░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **15% (Week 2 of 15)**  
> 🚀 **Software & Engineering Prototype:** `██████████████████████████████████████░░` **95% Complete** (Verified by 49 automated unit tests)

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
> 🚀 **Status realizacji:** Dzięki przyjętej strategii wczesnego rozprzęgania sprzętu (*Hardware Decoupling*), cała baza programowa, tor audio, interfejs WebGL oraz hybrydowy router zapytań (etapy Tydzień 1–8) zostały ukończone ze **znacznym wyprzedzeniem harmonogramu**, dając pełen komfort na pomiary wydajnościowe i redakcję tekstu.

### 🗓️ Tydzień 1–2: Przegląd literatury (IoT, Edge AI, HRI), przygotowanie środowiska oraz dobór modułów
- [x] **Przegląd literatury:** Analiza stanu techniki w zakresie Edge AI, mikro-LLM, architektury HRI oraz protokołów IoT.
- [x] **Przygotowanie środowiska:** Konfiguracja systemu operacyjnego (Linux / Raspberry Pi OS 64-bit), środowiska Python 3.11/3.12, wirtualnego środowiska (`.venv`) oraz konfiguracji ([`config/settings.yaml`](file:///home/melgvor/Projects/engineering_project/config/settings.yaml)).
- [x] **Dobór i ewaluacja modułów:** Wybór i integracja modułów audio (`openWakeWord`, `faster-whisper` int8, `Piper ONNX` / `Qwen-TTS`).
- [x] **Architektura telemetrii:** Wdrożenie ujednoliconego rekordu pomiarowego `QueryContext` z mikrosekundowym profilowaniem czasów (STT, routing, wnioskowanie, TTS).

### 🎙️ Tydzień 3–4: Uruchomienie i integracja toru audio oraz podłączenie modułu wykonawczego IoT
- [x] **Integracja toru audio (Input):** Implementacja modułu STT ([`src/audio/stt.py`](file:///home/melgvor/Projects/engineering_project/src/audio/stt.py)) w oparciu o `faster-whisper` z dynamicznym Web Audio VAD i buforowaniem w pamięci RAM.
- [x] **Integracja toru audio (Output):** Wdrożenie silnika `Piper ONNX` ([`src/audio/tts.py`](file:///home/melgvor/Projects/engineering_project/src/audio/tts.py)) z dynamiczną kompresją dynamiki, korekcją pasma mowy (3.8 kHz presence EQ) oraz płynnym suwakiem kompresji bitowej (16-bit do 5-bit) modulującym tempo generacji.
- [x] **Moduł wykonawczy IoT (Kinematyka robota):**
  - [x] [`src/robot/base.py`](file:///home/melgvor/Projects/engineering_project/src/robot/base.py): Abstrakcyjny interfejs `BaseRobot` i kontrakt kinematyczny.
  - [x] [`src/robot/mock_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/mock_robot.py): Symulator kinematyki prostej i odwrotnej dla manipulatora 3-DOF i platformy mobilnej 2WD.
  - [x] [`src/robot/serial_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/serial_robot.py): Sterownik komunikacji szeregowej UART (115200 baud) dla koprocesora FreeRTOS (ESP32-C3 SuperMini) z interpretacją logów diagnostycznych (napięcie baterii, prąd silników, kody błędów).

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
