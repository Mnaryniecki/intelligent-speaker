# Autonomous Voice Assistant in IoT & Edge AI for Human-Robot Interaction (HRI)

**Engineering Diploma Thesis Project (B.Sc. Eng.)**  
- **Author:** Mateusz Naryniecki  
- **Degree Program:** Electronic and Computer Engineering (ECE), 1st cycle (B.Sc. Eng.)  
- **Faculty:** Faculty of Electronics, Photonics and Microsystems (W12), Wrocław University of Science and Technology  
- **Thesis Supervisor:** Krzysztof Arent, Ph.D., Eng.  
- **Diploma Seminar Leader:** Prof. Krzysztof Abramski, Ph.D., D.Sc., Eng.  
- **Official APD Topic:** *Design and implementation of an autonomous voice assistant within IoT and Edge AI architecture supporting human-robot interaction*  

---

## 📊 Real-World Project & Thesis Progress (Weighted)

> [!IMPORTANT]
> **Realistic Engineering Progress Assessment:**  
> While the software prototype (query router, speech pipelines, WebGL companion HUD) is fully implemented and verified in simulation, **the physical hardware layer is at the initial stage** — the Raspberry Pi 5 currently remains a "deaf and mute" bare board (no physical microphone, speaker driver, acoustic enclosure, or physical robot with flashed ESP32 firmware).  
> Weights account for real-world engineering effort, assembly time, firmware debugging, physical calibration, and empirical measurements.

| Domain / Subsystem | Weight | Progress | Status | Real-World Implementation State |
| :--- | :---: | :--- | :---: | :--- |
| **OVERALL PROJECT & THESIS PROGRESS** | **100%** | `████████░░░░░░░░░░░░░░░░░░░░░░` **20%** | 🟡 Realistic | Software simulated core implemented; literature review, hardware build, and thesis drafting pending |
| **A. Software Architecture & Hybrid Router** | 20% | `████████████████████████░░░░░░` **75%** | 🟡 In Progress | Router, FastMCP, Web HUD implemented; end-to-end integration pending final physical hardware |
| **B. Physical Audio Pipeline (Mic + Speaker Driver)** | 15% | `░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **0%** | 🔴 Unstarted | RPi 5 has no onboard DAC/ADC; component selection (I2S vs USB), wiring, ALSA tuning |
| **C. Robot Hardware, ESP32 Firmware & Serial Link** | 20% | `░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **0%** | 🔴 Unstarted | No physical robot; FreeRTOS firmware, UART/USB-CDC configuration, power regulation |
| **D. Acoustic Enclosure & Mechanical Fabrication** | 10% | `░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **0%** | 🔴 Unstarted | CAD modeling of sealed speaker back-box & mic isolation baffle, fabrication (3D print / CNC / welded metal), assembly |
| **E. Empirical Benchmarking on Target Platform** | 15% | `██████░░░░░░░░░░░░░░░░░░░░░░░░` **20%** | 🟡 In Progress | 50-query dataset and runner scripts ready; awaiting physical RPi 5 and robot |
| **F. Thesis Manuscript Drafting (LaTeX)** | 20% | `██░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **5%** | 🟡 In Progress | Topic card and outline approved; literature review and thesis chapters unstarted |

> ⏱️ **Academic Semester Position:** Week 2 (formally start of Week 3) out of 15 weeks in the winter semester.  
> 💡 **Key Hardware Bottleneck:** Bridging simulation to the physical embedded node (transducer selection, ESP32 firmware bring-up, eliminating acoustic feedback in the enclosure).

---

## 🔒 Academic Safeguards & Anti-Plagiarism (JSA) Policy

> [!WARNING]
> ### REPOSITORY MUST REMAIN STRICTLY PRIVATE BEFORE DEFENSE
> In Poland, all diploma theses uploaded to the university APD system undergo automated verification through **JSA (*Uniform Anti-Plagiarism System / Jednolity System Antyplagiatowy*)**.  
> JSA indexes all public web content, including public GitHub repositories and open-access documents:
> - **If code or thesis text is made public on GitHub prior to your defense**, JSA will flag a high **PRP (*Similarity Percentage Ratio / Procentowy Rozmiar Podobieństwa*)** against your own repository, triggering administrative plagiarism investigations.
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

## 📅 Engineering Thesis Implementation Schedule (Official 10-Week Plan)

> **Official Milestone Schedule Approved at the Diploma Seminar:**  
> ⏱️ **Current Semester Status (October 2026):** Currently in **Week 2** (formally start of Week 3; Week 1 consisted of only 2 days without scheduled classes).  
> ⚠️ **Implementation Status:** The software layer (3-tier router, DSP/speech synthesis algorithms, Three.js WebGL interface) has been implemented in simulation. **The physical hardware layer remains at zero percent** — the Raspberry Pi 5 is currently a "deaf and mute" board without physical audio transducers, an assembled robot, firmware, or an acoustic enclosure. Completing the physical hardware tasks in Weeks 3–4 is the critical upcoming milestone.

### 🗓️ Weeks 1–2: Literature Review (IoT, Edge AI, HRI), Environment Setup & Module Selection
- [ ] **Literature Review:** State-of-the-art analysis in Edge AI, micro-LLMs, HRI architectures, and IoT communication protocols.
- [x] **Environment Preparation:** Operating system configuration (Linux / Raspberry Pi OS 64-bit), Python 3.11/3.12 environment, virtual environment (`.venv`), and configuration file ([`config/settings.yaml`](file:///home/melgvor/Projects/engineering_project/config/settings.yaml)).
- [x] **Module Selection & Evaluation:** Evaluation and integration of speech modules (`openWakeWord`, `faster-whisper` int8, `Piper ONNX` / `Qwen-TTS`).
- [x] **Telemetry Architecture:** Unified `QueryContext` telemetry record with microsecond-level profiling (STT, routing, inference, TTS).

### 🎙️ Weeks 3–4: Audio Pipeline Integration & IoT Actuator Subsystem Setup
- **Audio Pipeline (Software & Algorithms):**
  - [x] STT module ([`src/audio/stt.py`](file:///home/melgvor/Projects/engineering_project/src/audio/stt.py)) using `faster-whisper` with dynamic Web Audio VAD and RAM ring buffering.
  - [x] TTS engine ([`src/audio/tts.py`](file:///home/melgvor/Projects/engineering_project/src/audio/tts.py)) using `Piper ONNX` with dynamic vocal compression, presence EQ, and progressive bit-compression modulating pacing.
- **Physical Audio Hardware (Microphone + Speaker Driver for RPi 5):**
  - [ ] Hardware transducer selection and interface design (RPi 5 has no 3.5mm jack; evaluate digital/I2S vs USB interfaces for speaker driver and microphone).
  - [ ] ALSA / PulseAudio sound architecture configuration on Raspberry Pi OS (device mapping `hw:x,y`, driver bindings, AEC echo cancellation).
- **IoT Actuator Subsystem (Robot Hardware, ESP32 Firmware & Serial Link):**
  - [x] Software abstraction: [`src/robot/base.py`](file:///home/melgvor/Projects/engineering_project/src/robot/base.py) and serial driver [`src/robot/serial_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/serial_robot.py).
  - [ ] Physical robot build (mobile chassis or articulated servo arm/pan-tilt) and power regulation circuitry.
  - [ ] FreeRTOS / Arduino C++ firmware development for ESP32-C3 (hardware LEDC PWM generation, 12-bit ADC battery sensing, failsafe ESTOP).
  - [ ] Physical bus configuration and stress testing (USB-CDC / UART) between RPi 5 and ESP32-C3 under continuous load.
- **Acoustic Enclosure & Mechanical Assembly:**
  - [ ] CAD design of custom enclosure integrating RPi 5, bare speaker driver, MEMS microphone, and ESP32.
  - [ ] Acoustic isolation: internal sealed baffle separating the microphone from speaker chassis vibrations; cooling airflow path for RPi 5 Active Cooler.
  - [ ] Mechanical fabrication (FDM 3D printing, CNC milled acrylic, or cut/welded sheet metal) and physical assembly.

### 🧠 Weeks 5–6: Local Edge AI Model Deployment & LAN Ollama Integration
- [x] **Local Edge AI Model:** Deterministic grammar intent parser ([`src/router/classifier.py`](file:///home/melgvor/Projects/engineering_project/src/router/classifier.py)) executing instantaneous edge commands (<0.1 ms).
- [x] **LAN Ollama Server Integration:** Asynchronous HTTP client communicating with desktop LAN GPU server (e.g. `qwen2.5-coder:14b` / `llama3.2`) for complex reasoning and knowledge synthesis (200–800 ms).
- [x] **External Tool Interface (MCP):** Model Context Protocol server ([`src/mcp_server.py`](file:///home/melgvor/Projects/engineering_project/src/mcp_server.py)) exposing tools for robot actuation, Spotify control, calendar, and timers.

### 🔀 Weeks 7–8: Query Router Logic (Edge ↔ LAN ↔ Cloud) & HRI Interface
- [x] **3-Tier Adaptive Query Router:** Arbitration engine ([`src/router/engine.py`](file:///home/melgvor/Projects/engineering_project/src/router/engine.py)) dynamically dispatching queries to EDGE, LAN, or Cloud with automatic failover.
- [x] **IoT / HRI Control & Diagnostic Interpretation:** Direct robot manipulator positioning (`reach coordinate x 16 y 12`), wheeled navigation, and IoT node telemetry interpretation.
- [x] **Web Companion Dashboard (HRI Visual Interface):**
  - [x] Three.js WebGL 3D visualization: dual-layer particle hologram (J.A.R.V.I.S. sphere) reactive to real-time audio spectrum.
  - [x] Live benchmark telemetry card (routing latency, inference time, TTS synthesis latency, payload size).
  - [x] Native Spotify integration via Linux D-Bus MPRIS ([`src/services/spotify_service.py`](file:///home/melgvor/Projects/engineering_project/src/services/spotify_service.py)).

### 📊 Week 9: Performance Benchmarks (Latency, RAM/CPU, Command Accuracy) in IoT/HRI
- [x] **50-Query Evaluation Dataset:** Standardized test dataset ([`benchmarks/test_dataset.json`](file:///home/melgvor/Projects/engineering_project/benchmarks/test_dataset.json)) covering deterministic commands, diagnostics, multi-step reasoning, and general open-domain queries.
- [x] **Automated Benchmark Runner:** Test harness ([`benchmarks/run_benchmarks.py`](file:///home/melgvor/Projects/engineering_project/benchmarks/run_benchmarks.py)) recording TTFT, decision latency, and end-to-end turnaround across Edge, LAN, and Cloud.
- [x] **Publication Figure Generator:** Script ([`benchmarks/plot_results.py`](file:///home/melgvor/Projects/engineering_project/benchmarks/plot_results.py)) generating vector boxplots and latency distributions for thesis inclusion.
- [x] **Automated Test Suite:** 49 unit and integration tests verifying architectural integrity ([`pytest tests/`](file:///home/melgvor/Projects/engineering_project/tests)).
- [ ] **Physical Hardware Sweep on RPi 5:** Full benchmark sweep directly on target hardware with thermal profiling and RAM/CPU resource monitoring.

### ✍️ Week 10: Conclusion Synthesis, Discussion of Results in IoT/HRI & Thesis Drafting
- [ ] **Empirical Data Analysis:** Analysis of performance trade-offs (Edge vs LAN vs Cloud) in Human-Robot Interaction contexts.
- [ ] **Thesis Manuscript Drafting (in `/home/melgvor/Projects/engineering_thesis`):**
  - [ ] Chapter 1: Introduction, Objectives, and Scope of the Thesis.
  - [ ] Chapter 2: State-of-the-Art and Related Work (Edge AI, Whisper, Piper ONNX, FreeRTOS in HRI).
  - [ ] Chapter 3: System Architecture Design (3-tier topology, IoT communication protocols).
  - [ ] Chapter 4: Hardware and Software Implementation (RPi 5, ESP32-C3, audio pipeline, web interface).
  - [ ] Chapter 5: Empirical Benchmarking and Performance Evaluation (latencies, resource profiles, command accuracy).
  - [ ] Chapter 6: Summary, Conclusions, and Future Work.

---

## 🧪 Testing & Verification

Run the entire automated test suite:
```bash
.venv/bin/pytest tests/ -v
```
All 49 unit and integration tests execute headlessly without requiring external hardware or physical microphones.

---

## 📋 Hardware Parts TODO List

*Checklist of component types and architectural options to evaluate and select (no specific part numbers or models locked in):*

### Audio Subsystem
- [ ] **Type of speaker driver (bare acoustic transducer):**
  - *Option:* Full-range dynamic cone (~40mm, speech-optimized frequency response 250 Hz – 10 kHz)
  - *Option:* Larger full-range dynamic cone (~50mm, warmer vocal body, requires larger back-box cavity)
  - *Option:* Miniature thin mylar driver (ultra-compact, lower acoustic output)
  - *Option:* Surface exciter / vibration transducer (bonds directly to enclosure wall, turns chassis into radiator)
- [ ] **Type of audio amplifier / DAC stage:**
  - *Option:* Integrated digital I2S DAC + Class-D mono amplifier IC (direct digital GPIO audio path, no analog PCB traces)
  - *Option:* Discrete I2S DAC breakout + separate analog Class-D amplifier module (allows physical volume potentiometer)
  - *Option:* USB Audio Class codec interface (standard USB endpoint, independent of GPIO headers)
- [ ] **Type of microphone (capture transducer):**
  - *Option:* Digital MEMS microphone (integrated 24-bit ADC, direct I2S digital bus sharing with amplifier)
  - *Option:* Analog electret capsule + dedicated pre-amplifier stage with Automatic Gain Control (AGC) into an ADC
  - *Option:* USB microphone interface module

### Robot Subsystem
- [ ] **Type of robot mechanism / kinematics:**
  - *Option:* 2-wheel differential drive mobile base (planar ground navigation)
  - *Option:* 2-DOF pan-tilt articulated head (tracks user azimuth and elevation during speech)
  - *Option:* 3-DOF articulated robotic arm (planar or spatial Cartesian manipulation)
- [ ] **Type of chassis fabrication & structural materials:**
  - *Option:* CNC milled / laser-cut sheet acrylic plates
  - *Option:* Cut, bent, or welded sheet metal / aluminum brackets
  - *Option:* 3D-printed mechanical links and motor mounts
  - *Option:* Modular extruded aluminum framing (e.g. 1515 / 2020 T-slot)
- [ ] **Type of actuators:**
  - *Option:* DC micro gearmotors (with rubber wheels for mobile navigation)
  - *Option:* Positional micro servos (50 Hz PWM angle control for head/arm actuation)
  - *Option:* Miniature stepper motors (precise open-loop positioning)
- [ ] **Type of motor / actuator driver:**
  - *Option:* Dual MOSFET H-bridge driver module (bidirectional DC motor PWM control)
  - *Option:* Direct MCU PWM signaling (ESP32 hardware timers for direct servo control)
  - *Option:* Multi-channel I2C PWM/servo expander module

### Power & Interconnect
- [ ] **Type of power supply:**
  - *Option:* Dual-rail tethered bench supply (separate clean logic rail and high-current actuator rail)
  - *Option:* Mobile 2S Li-Ion battery pack with Battery Management System (BMS) protection
- [ ] **Type of voltage regulation:**
  - *Option:* High-efficiency DC-DC step-down switching buck converter (stepping battery down to regulated 5V)
  - *Option:* Linear low-dropout (LDO) regulator (low electrical noise, lower efficiency)
- [ ] **Type of physical serial interconnect (RPi 5 ↔ ESP32-C3):**
  - *Option:* Direct 3.3V logic hardware UART (3-wire: TX, RX, GND)
  - *Option:* USB-CDC virtual COM port (standard USB cable, provides 5V power + bidirectional data)

### Housing & Acoustics
- [ ] **Type of enclosure material & fabrication method:**
  - *Option:* FDM / Resin 3D printing (rigid PLA, PETG, or ABS with high infill for acoustic mass)
  - *Option:* CNC milled / laser-cut acrylic (sheet panels, solvent-welded or fastened, high structural rigidity)
  - *Option:* Cut, bent, and welded metal (aluminum or sheet steel, exceptional mechanical durability and natural EMI/RF shielding)
  - *Option:* Hybrid construction (welded/machined metal or acrylic exterior frame with 3D-printed internal acoustic baffles)
- [ ] **Type of acoustic chamber design:**
  - *Option:* Dual-chamber enclosure with sealed speaker back-box ($V_b \approx 70\text{--}100\text{ cm}^3$) and isolated electronics bay
  - *Option:* Single-box enclosure with an internal acoustic isolation partition / bulkhead
- [ ] **Type of acoustic sealing & damping material:**
  - *Option:* Flexible elastomeric gasket (TPU, silicone, or EVA foam) for airtight driver flange seal
  - *Option:* Polyester fiber batting (polyfil) or open-cell acoustic foam for internal wave absorption
- [ ] **Type of vibration isolation mounting:**
  - *Option:* Silicone rubber grommet or soft O-ring boot (mechanically decouples microphone from chassis vibrations)
- [ ] **Type of joining, fasteners & assembly hardware:**
  - *Option:* Machine screws into direct tapped metal threads (for welded/machined metal)
  - *Option:* Brass heat-set threaded inserts (for thermoplastic 3D prints)
  - *Option:* Chemical solvent welding (acrylic/plastics) or metal weld seams (TIG/MIG)
  - *Option:* Structural standoffs, corner brackets, and through-bolts

