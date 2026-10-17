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

## 🔬 Hardware Research & Component Bill of Materials (BOM)

> [!NOTE]
> **Ground-Up Hardware Design Principle:**  
> To fulfill the academic and practical requirements of an Electronic and Computer Engineering thesis, the physical node is constructed from **discrete embedded components and raw transducers** rather than pre-assembled consumer peripherals (no packaged USB sound cards or Bluetooth speakers).  
> **Fixed Anchor Platforms:**  
> - **Primary Edge Processor:** Raspberry Pi 5 (8GB) — Broadcom BCM2712, RP1 I/O Controller (No onboard analog DAC/ADC, no 3.5mm jack).  
> - **Real-Time Actuator Coprocessor:** ESP32-C3 SuperMini — RISC-V 160MHz, native USB-CDC, 12-bit ADC, LEDC hardware PWM.  
> All other physical components below are currently undergoing architectural trade-off research for later procurement.

### 1. Acoustic Output: Bare Speaker Drivers (Raw Transducers)
*The system uses an unboxed bare dynamic transducer mounted directly into a custom 3D-printed acoustic enclosure.*

| Component Candidate | Specs (Impedance / Power / Size) | Resonant Freq ($F_s$) & Bandwidth | Acoustic & Enclosure Trade-offs | Evaluation Status |
| :--- | :--- | :--- | :--- | :---: |
| **Candidate A: 40mm Full-Range Dynamic Cone** *(e.g. PUI Audio / Visaton / generic)* | 4Ω, 3W RMS (5W Peak), $\varnothing 40\text{ mm}$, Depth $\sim 20\text{ mm}$ | $F_s \approx 280\text{ Hz}$, $250\text{ Hz} - 10\text{ kHz}$, Sensitivity $\sim 84\text{ dB/W/m}$ | **Optimal for speech synthesis.** Very compact footprint; requires a sealed back-box cavity of $V_b \approx 70\text{--}90\text{ cm}^3$ to prevent acoustic dipole short-circuit. | 🟡 Candidate |
| **Candidate B: 50mm Full-Range Dynamic Cone** | 4Ω, 5W RMS, $\varnothing 50\text{ mm}$, Depth $\sim 25\text{ mm}$ | $F_s \approx 180\text{ Hz}$, $150\text{ Hz} - 12\text{ kHz}$, Sensitivity $\sim 86\text{ dB/W/m}$ | Deeper vocal resonance and warmer timbre (Jarvis/Piper TTS); requires a larger enclosure ($V_b \ge 120\text{ cm}^3$) and higher driver current. | 🟡 Candidate |
| **Candidate C: 28mm Miniature Mylar Driver** | 8Ω, 2W, $\varnothing 28\text{ mm}$, Depth $\sim 11\text{ mm}$ | $F_s \approx 450\text{ Hz}$, $400\text{ Hz} - 8\text{ kHz}$, Sensitivity $\sim 80\text{ dB/W/m}$ | Ultra-compact and low power; vocal reproduction is thin and lacks lower-mid clarity. | 🟡 Candidate |
| **Candidate D: Surface Exciter Transducer** *(e.g. Dayton Audio DAEX25)* | 4Ω, 5W, $\varnothing 25\text{ mm}$ voice coil | Depends entirely on substrate stiffness | Bonds directly to the 3D-printed enclosure wall, turning the shell itself into the acoustic radiator. Eliminates speaker grille cutout, but high risk of direct vibration transfer to microphone. | 🟡 Candidate |

### 2. Audio Amplifier & DAC Stages (RPi 5 Driving Stage)
*Since the RPi 5 lacks an analog DAC/headphone jack, digital audio must be converted and amplified.*

| Topology / IC Candidate | Architecture & Interface | Power & Efficiency | Pros & Cons | Evaluation Status |
| :--- | :--- | :--- | :--- | :---: |
| **1. MAX98357A (Integrated I2S DAC + Amp)** | Mono Class-D, Direct I2S Digital Input (BCLK, LRCLK, DIN) | Up to 3.2W into 4Ω @ 5V, >92% efficiency | **Direct digital-to-speaker path.** Zero analog audio traces on PCB/wiring; hardware pin-selectable gain (3dB to 15dB); directly driven by Pi 5 RP1 I2S bus. | 🟡 Candidate |
| **2. PCM5102A + PAM8302A / PAM8403** | Discrete 32-bit I2S Stereo DAC $\rightarrow$ Analog Line-Out $\rightarrow$ Class-D Mono/Stereo Amp | 2.5W–3W into 4Ω @ 5V | Clean DAC specifications; allows manual analog volume potentiometer insertion; higher component count and sensitive to EMI on analog interconnects. | 🟡 Candidate |
| **3. Discrete Transistor / Op-Amp Stage (Class-AB)** | DAC $\rightarrow$ BJT/MOSFET push-pull stage | 1W–2W, ~50–60% efficiency | Maximum pedagogical/discrete electronics depth for thesis, but high heat dissipation inside small 3D-printed enclosure and requires dual supply rails. | 🟡 Candidate |

### 3. Acoustic Input: Bare Microphone Transducers (Audio Capture)

| Transducer Candidate | Technology & Interface | Sensitivity & SNR | Acoustic Integration & Wiring | Evaluation Status |
| :--- | :--- | :--- | :--- | :---: |
| **1. INMP441 MEMS Breakout** | Bottom-port digital MEMS with on-chip 24-bit I2S ADC | $-26\text{ dBFS}$, $\text{SNR} = 61\text{ dBA}$, flat $60\text{ Hz} - 15\text{ kHz}$ | **Direct I2S bus sharing.** Shares BCLK (GPIO 18) and LRCLK (GPIO 19) with MAX98357A; Data out connects to RPi 5 GPIO 20 (DIN). Requires silicone isolation boot over acoustic port. | 🟡 Candidate |
| **2. SPH0645LM4H / ICS-43434 MEMS** | Top-port digital MEMS, precision I2S output | $-26\text{ dBFS}$, $\text{SNR} = 65\text{ dBA}$, high RF immunity | Top-port allows simpler mounting on top faceplate; native 3.3V logic; high dynamic range for room-level voice detection. | 🟡 Candidate |
| **3. Electret Capsule (C9767) + MAX9814 Preamp** | Analog electret capsule with Automatic Gain Control (AGC) $\rightarrow$ External ADC (ADS1115 / ESP32) | Variable gain (40dB / 50dB / 60dB) | Hardware AGC evens out quiet/loud voices, but analog wiring between mic and ADC is susceptible to PWM motor noise and Pi 5 switching supply ripple. | 🟡 Candidate |

### 4. Robot Mechanism & Actuator Options (ESP32-C3 Controlled)

| Mechanism Architecture | Physical Components & Motors | Motor / Servo Driver IC | Degrees of Freedom & Kinematics | Evaluation Status |
| :--- | :--- | :--- | :--- | :---: |
| **Architecture A: 2WD Differential Mobile Base** | 2x N20 micro metal gearmotors (6V, 200 RPM) or TT motors + rubber wheels + caster ball | **DRV8833** or **TB6612FNG** dual MOSFET H-bridge (1.2A/ch, low $R_{DS(on)}$) | 2-DOF planar navigation (differential drive kinematics implemented in `src/robot/mock_robot.py` and `serial_robot.py`). | 🟡 Candidate |
| **Architecture B: 2-DOF Pan-Tilt Articulated Head** | 2x TowerPro SG90 (nylon) or MG90S (metal gear) micro servos + pan-tilt bracket | Direct ESP32-C3 LEDC hardware PWM (50Hz timer, 14-bit resolution) | Azimuth ($\pm 90^\circ$) and Elevation ($-30^\circ$ to $+60^\circ$) tracking. Animates robot gaze toward user during speech synthesis. | 🟡 Candidate |
| **Architecture C: 3-DOF Planar Articulated Arm** | 3x SG90/MG90S servos + laser-cut/3D-printed 2-link arm + end-effector clamp | Direct ESP32-C3 PWM or PCA9685 I2C 16-channel servo driver | Inverse Kinematics ($x, y$ Cartesian positioning) matching `arm_robot.yaml` workspace profile. | 🟡 Candidate |

### 5. Interconnect & Serial Communication Options (RPi 5 ↔ ESP32-C3)

| Interconnect Method | Physical Wiring | Linux Endpoint / Configuration | Latency & Reliability | Evaluation Status |
| :--- | :--- | :--- | :--- | :---: |
| **Option 1: Direct Hardware UART (GPIO)** | 3 wires: RPi 5 GPIO 14 (TX) $\rightarrow$ ESP32 RX; RPi 5 GPIO 15 (RX) $\leftarrow$ ESP32 TX; Common GND | `/dev/serial0` (115200 baud). Requires `enable_uart=1` in `/boot/firmware/config.txt`. | Pure embedded serial connection; 3.3V logic matched; zero USB stack overhead. | 🟡 Candidate |
| **Option 2: Native USB-CDC (Virtual COM Port)** | Standard USB-C to USB-A / USB-C data cable | `/dev/ttyACM0` or `/dev/ttyUSB0`. Auto-aliased via udev rule (`/etc/udev/rules.d/99-robot.rules`). | Powers ESP32 directly from Pi 5 5V rail; robust galvanic isolation; simplified flashing via `esptool.py`. | 🟡 Candidate |

### 6. Power Distribution & Power Management Unit (PMU)

| Topology Candidate | Input Source & Batteries | Voltage Regulation & Rails | Telemetry & Safety | Evaluation Status |
| :--- | :--- | :--- | :--- | :---: |
| **Option A: Tethered Bench Supply (Split Rail)** | 5V 5A USB-C PD (Raspberry Pi 5) + secondary 5V/6V 2A rail for motors/servos | Isolated ground tie; prevents actuator voltage sag from causing RPi 5 brownout reset | Simplest for lab benchmarking; non-mobile. | 🟡 Candidate |
| **Option B: Mobile 2S Li-Ion Battery Pack** | 2x 18650 Li-Ion cells in series (7.4V nominal, 8.4V max) + 2S 10A BMS board | High-efficiency DC-DC step-down buck converter (e.g. MP1584EN or XL4015) stepping down to 5.1V for RPi 5 and 5.0V for actuators | 10kΩ/10kΩ resistor divider feeding ESP32-C3 ADC (GPIO 0) for real-time telemetry streaming (`Bat=X.XV (%)`). | 🟡 Candidate |

### 7. Acoustic Housing Materials & Mechanical Fasteners

| Category | Component / Material | Specification & Role in Acoustics |
| :--- | :--- | :--- |
| **Chassis Shell** | PLA or PETG (FDM 3D Printing) | Minimum wall thickness $\ge 2.4\text{ mm}$ (4 perimeters, 25% gyroid infill) to suppress cabinet wall resonance. |
| **Acoustic Gasket** | 1.0mm EVA foam or 3D-printed TPU 95A ring | Clamped between the bare speaker driver basket and the baffle to ensure airtight seal for the back-box. |
| **Acoustic Damping** | Polyester batting / polyfil or open-cell acoustic foam | ~1.0 gram loosely packed inside the $80\text{ cm}^3$ speaker back-box to absorb rear reflected waves. |
| **Vibration Isolator** | Silicone O-ring or soft polyurethane boot | Mounts between the MEMS mic PCB and enclosure to mechanically decouple the mic from chassis vibrations. |
| **Fasteners** | Brass heat-set threaded inserts (M2.5, M2) + socket cap screws | Embedded with soldering iron into 3D prints for secure mounting of RPi 5, ESP32, and speaker flange. |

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
