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
> **Engineering Implementation Status:**  
> The dual-node distributed architecture is operational: the Raspberry Pi 5 runs as an autonomous Edge AI master (Debian 13 Trixie, Piper TTS ONNX, faster-whisper, FastAPI Web Companion HUD), offloading complex multi-step reasoning to the host workstation GPU (Ollama `llama3.1:8b`) and commanding a 7-DOF Franka Emika Panda manipulator inside Webots over LAN. Physical I2S microphone/speaker hardware is scheduled for delivery and bring-up on Friday.

| Domain / Subsystem | Weight | Progress | Status | Real-World Implementation State |
| :--- | :---: | :--- | :---: | :--- |
| **OVERALL PROJECT & THESIS PROGRESS** | **100%** | `██████████████░░░░░░░░░░░░░░░░` **45%** | 🟢 On Track | Core 3-tier routing, Webots Panda HRI, RPi 5 edge node, and Web HUD operational; audio bring-up Friday |
| **A. Software Architecture & Hybrid Router** | 20% | `████████████████████████████░░` **95%** | 🟢 Operational | 3-tier arbitration (<1ms Edge, ~1.3s LAN LLM, Cloud), tool function calling, settling delays |
| **B. Raspberry Pi 5 Edge AI Node** | 15% | `██████████████████████████░░░░` **85%** | 🟢 Operational | Debian 13 aarch64, Piper ONNX runtime, `jarvis` CLI wrapper, `jarvis-mon`, systemd user service |
| **C. Robot Kinematics & Webots HRI Simulation** | 20% | `███████████████████████████░░░` **90%** | 🟢 Operational | Webots 7-DOF Franka Panda + claw, inverse kinematics bridge over LAN, FastMCP tool parity |
| **D. Physical Audio Pipeline (I2S Mic + Speaker)** | 15% | `████░░░░░░░░░░░░░░░░░░░░░░░░░░` **15%** | 🟡 Hardware En Route | Piper ONNX synthesis verified on Pi CPU (RTF 0.105); I2S hardware arriving Friday for ALSA integration |
| **E. Empirical Benchmarking on Target Platform** | 15% | `██████████████░░░░░░░░░░░░░░░░` **50%** | 🟡 In Progress | 50-query dataset, automated test harness, microsecond telemetry profiling active in live sessions |
| **F. Thesis Manuscript Drafting (LaTeX)** | 15% | `██░░░░░░░░░░░░░░░░░░░░░░░░░░░░` **5%** | 🟡 In Progress | APD approved topic card, system design chapters mapped; manuscript drafting in parallel |

---

## 🔒 Academic Safeguards & Anti-Plagiarism (JSA) Policy

> [!WARNING]
> ### REPOSITORY MUST REMAIN STRICTLY PRIVATE BEFORE DEFENSE
> In Poland, all diploma theses uploaded to the university APD system undergo automated verification through **JSA (*Uniform Anti-Plagiarism System / Jednolity System Antyplagiatowy*)**.  
> JSA indexes all public web content, including public GitHub repositories and open-access documents:
> - **If code or thesis text is made public on GitHub prior to your defense**, JSA will flag a high **PRP (*Similarity Percentage Ratio / Procentowy Rozmiar Podobieństwa*)** against your own repository, triggering administrative plagiarism investigations.
> - **Separation of Concerns:** Software source code resides in this private repository. The LaTeX manuscript directory is maintained strictly separate and blocked by `.gitignore`.

---

## 🏛️ Distributed System Topology

```
                          ┌────────────────────────────────────────────────────────┐
                          │            WORKSTATION PC (192.168.50.210)             │
                          │                                                        │
                          │  ┌──────────────────────────────────────────────────┐  │
                          │  │  WEBOTS ROBOTICS SIMULATOR (Industrial Physics)  │  │
                          │  │   - Franka Emika Panda 7-DOF Manipulator Arm     │  │
                          │  │   - PandaHand Two-Finger Claw Gripper            │  │
                          │  │   - REST Control Bridge (scripts/webots_bridge)  │  │
                          │  │     listening on http://0.0.0.0:9090             │  │
                          │  └────────────────────────▲─────────────────────────┘  │
                          │                           │ Local IPC / LAN            │
                          │  ┌────────────────────────┴─────────────────────────┐  │
                          │  │  TIER 2 LAN LLM SERVER (Ollama on NVIDIA GPU)    │  │
                          │  │   - Model: llama3.1:8b / qwen2.5-coder:3b        │  │
                          │  │   - Native Tool Calling & Trajectory Generation  │  │
                          │  │   - Listening on http://0.0.0.0:11434            │  │
                          │  └────────────────────────▲─────────────────────────┘  │
                          └───────────────────────────┼────────────────────────────┘
                                                      │ LAN Ethernet / Wi-Fi
                                                      │ (192.168.50.x)
                          ┌───────────────────────────▼────────────────────────────┐
                          │         RASPBERRY PI 5 EDGE MASTER (192.168.50.164)    │
                          │                                                        │
                          │  ┌──────────────────────────────────────────────────┐  │
                          │  │  HYBRID ADAPTIVE QUERY ROUTER (src/router/)      │  │
                          │  │   - Tier 1 Edge: Deterministic Regexes (<1 ms)   │  │
                          │  │   - Tier 2 LAN:  Ollama GPU Offload (~1.3s)      │  │
                          │  │   - Tier 3 Cloud: Fallback Gateway               │  │
                          │  └────────┬───────────────────────────────┬─────────┘  │
                          │           │                               │            │
                          │  ┌────────▼────────────────┐  ┌───────────▼─────────┐  │
                          │  │  AUDIO FRONTEND & TTS   │  │  WEB COMPANION HUD  │  │
                          │  │   - Piper ONNX (CPU)    │  │   - FastAPI + WebGL │  │
                          │  │   - faster-whisper STT  │  │   - Three.js 3D Orb │  │
                          │  │   - I2S ALSA Driver     │  │   - Port 8000 (LAN) │  │
                          │  └─────────────────────────┘  └─────────────────────┘  │
                          │                                                        │
                          │  ┌──────────────────────────────────────────────────┐  │
                          │  │  MONITORING & CLI TOOLS                          │  │
                          │  │   - `jarvis`: Global interactive console         │  │
                          │  │   - `jarvis-mon`: SoC temp, frequency, RAM RSS   │  │
                          │  │   - `jarvis.service`: Background systemd daemon  │  │
                          │  └──────────────────────────────────────────────────┘  │
                          └────────────────────────────────────────────────────────┘
```

---

## 🚀 Quickstart: Running & Interacting with the System

### 1. Launching the Webots Robot Simulation (on Workstation PC)
1. Open Webots:
   ```bash
   /usr/local/webots/bin/webots /usr/local/webots/projects/robots/franka_emika/panda/worlds/panda.wbt
   ```
2. Verify the `PandaHand` two-finger claw is attached to `endEffectorSlot` and `controller` is set to `"<extern>"`.
3. Start the workstation bridge:
   ```bash
   cd ~/Projects/engineering_project
   python3 scripts/webots_bridge.py
   ```
   *Bridge confirms listening on `http://0.0.0.0:9090`.*

### 2. Running J.A.R.V.I.S. on the Raspberry Pi 5
Connect to the Pi over SSH:
```bash
ssh melgvor@jarvis-pi5.local
```
Launch the interactive voice/console assistant bound to the Webots arm:
```bash
jarvis --robot webots
```

### 3. Accessing the 3D Web Companion Dashboard
The dashboard runs automatically on the Pi as a systemd user service (`jarvis.service`):
- Open in any browser on the LAN: **`http://jarvis-pi5.local:8000`** *(or `http://192.168.50.164:8000`)*
- Features: Real-time Three.js particle core, live Cartesian coordinates, joint angles, and interactive query testing.

To monitor Pi 5 hardware health (SoC thermal, throttled flags, CPU clocks, RAM):
```bash
jarvis-mon
```

### 4. Running Verification Tests
Execute the full test suite (49 tests covering routing, MCP tools, audio engines, and web app):
```bash
.venv/bin/pytest tests/ -v
```

---

## 🌟 Core System Capabilities

### 1. Adaptive 3-Tier Latency Arbitration ([`src/router/engine.py`](file:///home/melgvor/Projects/engineering_project/src/router/engine.py))
- **Tier 1 (EDGE Node - <1 ms)**: Deterministic intent grammar instantly actuates robot commands, queries telemetry, or toggles audio on the edge.
  - Examples: `open gripper`, `close gripper`, `move to origin`, `emergency stop`, `what time is it`.
- **Tier 2 (LAN Node - ~1.3s)**: Offloads fuzzy natural language, spatial reasoning, and multi-step trajectories to the host PC GPU running Ollama (`llama3.1:8b`).
  - Examples: `do 3 random movements`, `move to x 25 y 10 z 15 and close gripper`, `tell me a joke about robotics`.
  - **Sequential Settling Control:** Implements 1.2s Cartesian interpolation pauses and 0.9s claw transit delays so physical simulated motors physically travel before receiving subsequent targets.
- **Tier 3 (CLOUD Node)**: Automatic failover gateway for open-domain web synthesis when LAN is offline.

### 2. Webots Franka Emika Panda HRI Interface ([`src/robot/webots_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/webots_robot.py))
- **7-DOF Kinematics:** Joint angle mapping and inverse kinematics solver mapping Cartesian task-space coordinates ($X, Y, Z$ in cm) to shoulder, elbow, and wrist angles.
- **Claw Actuation:** Smooth 0.05 m/s physical finger transit between 0.04m (open) and 0.005m (closed).
- **Polymorphic Contract:** Implements [`BaseRobot`](file:///home/melgvor/Projects/engineering_project/src/robot/base.py) allowing transparent switching between mock simulations, physical serial devices, and Webots.

### 3. Model Context Protocol (MCP) Server ([`src/mcp_server.py`](file:///home/melgvor/Projects/engineering_project/src/mcp_server.py))
- Standardized JSON-RPC interface over stdio exposing robot actuation tools (`move_cartesian`, `set_gripper`, `step_servo`, `emergency_stop`), passive telemetry resources (`robot://state`, `robot://telemetry`), and diagnostic inspection prompts.

### 4. High-Fidelity Edge Neural TTS ([`src/audio/tts.py`](file:///home/melgvor/Projects/engineering_project/src/audio/tts.py))
- **Engine:** Piper ONNX running directly on the Raspberry Pi 5 CPU (ARM NEON optimized).
- **Voice Models:** Includes 4 local ONNX voice profiles:
  - `ryan`: Crisp, energetic assistant (default).
  - `bryce`: Warm studio narrator.
  - `alan`: Low-pitch British voice.
  - `cori`: Natural female voice.
- **Performance:** Synthesizes 3.6s of speech in ~380 ms (Real-Time Factor: **0.105**).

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
│   ├── settings.yaml           # Endpoints (Ollama, Webots), thresholds, voice profiles
│   ├── calendar.json           # Local calendar store
│   └── robots/                 # Kinematic specifications for arm and mobile platforms
├── models/
│   └── piper/                  # On-device Piper ONNX neural voice models
├── scripts/
│   └── webots_bridge.py        # Workstation Webots Franka Panda HTTP REST bridge (:9090)
├── src/
│   ├── audio/
│   │   ├── stt.py              # faster-whisper STT & dynamic VAD
│   │   └── tts.py              # Piper ONNX neural TTS (decoupled from PyTorch)
│   ├── robot/
│   │   ├── base.py             # Abstract polymorphic BaseRobot interface
│   │   ├── mock_robot.py       # Headless kinematics simulator
│   │   ├── serial_robot.py     # Physical hardware serial driver
│   │   ├── webots_robot.py     # LAN driver for Webots Franka Panda arm
│   │   └── gui_viewer.py       # Desktop 2D kinematics visualizer
│   ├── router/
│   │   ├── classifier.py       # Deterministic intent matching & regex grammar
│   │   └── engine.py           # 3-tier routing state machine & profiler
│   ├── services/
│   │   ├── media.py            # Audio media stream manager
│   │   ├── spotify_service.py  # Native Linux D-Bus MPRIS controller
│   │   ├── calendar.py         # Agenda management
│   │   └── timer.py            # Async countdown tracking
│   ├── web/
│   │   ├── app.py              # FastAPI companion server (:8000)
│   │   └── static/             # Three.js 3D particle core, HTML/CSS HUD
│   ├── mcp_server.py           # Model Context Protocol (MCP) stdio server
│   └── schema.py               # Shared Pydantic data schemas
└── tests/
    ├── test_mcp.py             # FastMCP tool verification
    ├── test_router.py          # 3-Tier classification and fallback tests
    ├── test_speaker_services.py# Calendar and timer service tests
    ├── test_spotify_service.py # MPRIS controller tests
    ├── test_stt.py             # Whisper audio transcription tests
    ├── test_tts.py             # Piper neural synthesis tests
    └── test_web_app.py         # FastAPI companion endpoint tests
```

---

## 📅 Thesis Milestone Roadmap

- [x] **Week 1–2: Architecture & Speech Selection:** Decoupled edge TTS, implemented 3-tier arbitration engine.
- [x] **Week 3–4: Edge Node & Robotics Simulation:**
  - [x] Raspberry Pi 5 Linux edge bring-up (`jarvis-pi5`, Debian 13).
  - [x] Webots Franka Emika Panda 7-DOF arm simulation with Cartesian IK and physical claw.
  - [x] Webots REST bridge and polymorphic LAN robot driver.
  - [x] Web Companion HUD with Three.js particle orb and real-time telemetry streaming.
- [ ] **Week 5: Physical Audio Hardware Bring-Up:**
  - [ ] Connect arriving I2S microphone and speaker driver to Pi 5 GPIO.
  - [ ] Configure ALSA device trees in `/boot/firmware/config.txt`.
  - [ ] End-to-end voice loop: spoken voice $\rightarrow$ `faster-whisper` $\rightarrow$ Router $\rightarrow$ Robot / TTS.
- [ ] **Week 6: Cloud Tier 3 Finalization:** Connect OmniRoute / external LLM gateway for open-domain fallback.
- [ ] **Week 7–8: Empirical Data Collection:** Execute 50-query latency, thermal, and RAM benchmark suites.
- [ ] **Week 9–10: Thesis Manuscript Drafting:** Complete LaTeX monograph chapters in `/home/melgvor/Projects/engineering_thesis`.

---

## 🧪 Testing & Verification

Run the entire verification test suite:
```bash
.venv/bin/pytest tests/ -v
```
All 49 unit and integration tests run headlessly on both x86_64 and ARM64 platforms.
