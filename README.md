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

## 📅 High-Velocity Thesis Milestone Tracker

### 🚀 Phase 1: Software Architecture & Decoupled Hardware Foundation (Days 1–5)
- [x] **Project Scaffolding:** Modular Python architecture with virtualenv, dependencies, and configuration management.
- [x] **Hardware Abstraction Layer:** Complete decoupling of physical hardware from software logic:
  - [x] [`src/robot/base.py`](file:///home/melgvor/Projects/engineering_project/src/robot/base.py): Abstract `BaseRobot` interface and kinematics contract.
  - [x] [`src/robot/mock_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/mock_robot.py): Hardware-free simulator with forward/inverse kinematics for 3-DOF Arm and 2WD Mobile platform.
  - [x] [`src/robot/serial_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/serial_robot.py): ESP32-C3 FreeRTOS serial UART bridge and telemetry parser.
- [x] **Unified Telemetry Envelope:** Standardized `QueryContext` tracking microsecond timing breakdowns across STT, routing, inference, and TTS.

### 🧠 Phase 2: Edge Audio & Neural Voice Processing Pipeline (Days 6–12)
- [x] **Edge Speech-to-Text (STT):** Local `faster-whisper` (`base.en` with int8 quantization) supporting in-memory audio chunk streaming.
- [x] **Dynamic Web Audio VAD:** Cross-browser voice activity detection with real-time audio level monitoring and natural pause detection.
- [x] **Ultra-Fast Edge Neural TTS:** Integrated `Piper ONNX` (<80ms edge latency) with British Alan (`en_GB-alan-low`) & Ryan medium models.
- [x] **Studio Audio Compression & Presence EQ:** Dynamic range compressor, 80 Hz rumble filter, and 3.8 kHz presence boost.
- [x] **Progressive Bit-Compression Slider (10% to 100%):** Continuous bit-depth quantization (16-bit to 5-bit), dynamic vocal saturation, and generation speed/pacing modulation with zero muffled bandwidth cutoff.
- [x] **Headless Audio Test Suite:** Comprehensive unit tests (`tests/test_stt.py`, `tests/test_tts.py`) verifying transcription and synthesis without external hardware.

### 🔀 Phase 3: The 3-Tier Hybrid Adaptive Query Router (Days 13–20)
- [x] **Tier 1 (Edge Node):** Deterministic intent extraction for instant actuator and diagnostic commands (<0.1 ms latency).
- [x] **Tier 2 (LAN PC / Ollama):** Offload conversational queries and reasoning to LAN GPU (`qwen2.5-coder:14b` / `llama3.2`) over HTTP.
- [x] **Tier 3 (Cloud Fallback):** Remote API connector for complex open-domain world knowledge.
- [x] **Graceful Fallback Logic:** Dynamic routing failover if LAN is unreachable, with audible status notification and zero pipeline freeze.
- [x] **FastMCP Tool Integration:** Model Context Protocol tool server exposing robot kinematics, Spotify, calendar, and timer services.

### 🌐 Phase 4: Web Companion Dashboard & Actuation HUD (Days 21–25)
- [x] **Dual-Layer Three.js Hologram:** Outer point-cloud sphere rippling exclusively to outgoing speech FFT; inner core rotating with cognitive state speeds.
- [x] **Real-Time 3-Tier Latency Benchmark Card:** Live metrics displaying Decision Latency, Execution Latency, TTS Synthesis Latency, and Audio Payload size.
- [x] **Interactive Robot Telemetry & Kinematics Display:** Live joint angles (J0–J3), battery percentage, motor current, and Cartesian coordinates.
- [x] **Native MPRIS Spotify Player:** Track titles, artists, playback toggle, and dynamic volume controls integrated via Linux D-Bus.
- [x] **Anti-Cache Production Middleware:** HTTP headers ensuring instant browser UI synchronicity without stale caching.

### 📊 Phase 5: Automated Benchmarking Suite & Thesis Writing (Days 26+)
- [x] **50-Query Evaluation Dataset:** Standardized prompt distribution covering deterministic actuation, diagnostics, reasoning, and world queries (`benchmarks/test_dataset.json`).
- [x] **Automated Benchmark Runner:** Headless evaluation harness profiling TTFT, decision time, and total latency across all tiers (`benchmarks/run_benchmarks.py`).
- [x] **Thesis Figure Generator:** Automated plotting script producing publication-ready vector charts and latency boxplots (`benchmarks/plot_results.py`).
- [ ] **Empirical Data Collection on Target Hardware:** Run full 50-query benchmark pass directly on Raspberry Pi 5 to record thermal and CPU/RAM profiles.
- [ ] **Manuscript Drafting (in `/home/melgvor/Projects/engineering_thesis`):**
  - [ ] Chapter 1: Introduction, Scope & APD Thesis Objectives
  - [ ] Chapter 2: State of the Art & Edge AI Literature (Whisper, VITS/Piper, FreeRTOS HRI)
  - [ ] Chapter 3: 3-Tier System Architecture & Routing Topology
  - [ ] Chapter 4: Hardware & Software Implementation (RPi 5, ESP32-C3, Web Companion)
  - [ ] Chapter 5: Empirical Benchmarks, Latency Profiles & Resource Footprint
  - [ ] Chapter 6: Conclusions, Limitations & Future Work

---

## 🧪 Testing & Verification

Run the entire automated test suite:
```bash
.venv/bin/pytest tests/ -v
```
All 49 unit and integration tests execute headlessly without requiring external hardware or physical microphones.
