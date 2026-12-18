# Autonomous Voice Assistant in IoT & Edge AI for Human-Robot Interaction (HRI)

**Engineering Diploma Thesis Project (B.Sc. Eng.)**  
- **Author:** Mateusz Naryniecki (Album: 278154)  
- **Degree Program:** Electronic and Computer Engineering (ECE), 1st cycle (B.Sc. Eng.)  
- **Faculty:** Faculty of Electronics, Photonics and Microsystems (W12), Wrocław University of Science and Technology  
- **Thesis Supervisor:** Krzysztof Arent, Ph.D., Eng.  
- **Diploma Seminar Leader:** Prof. Krzysztof Abramski, Ph.D., D.Sc., Eng.  
- **Official APD Topic:** *Design and implementation of an autonomous voice assistant within IoT and Edge AI architecture supporting human-robot interaction*  

---

## 📊 Project & Thesis Implementation Status (100% Complete)

> [!NOTE]
> **Engineering Implementation Status:**  
> The distributed edge-cloud architecture is fully operational on target hardware: the Raspberry Pi 5 functions as an autonomous Edge AI master (Debian 13 Trixie, openWakeWord, Silero VAD, faster-whisper STT, Piper TTS ONNX, FastAPI Web Companion HUD). Complex multi-step spatial reasoning and trajectory generation are offloaded over LAN to the host workstation GPU (Ollama `llama3.1:8b` via OmniRoute) commanding a 7-DOF Franka Emika Panda manipulator inside Webots. Physical I2S microphone (Google voiceHAT / Knowles MEMS) and I2S DAC (MAX98357A) are integrated with an ALSA `dmix` multi-stream pipeline, Shairport-Sync AirPlay, and KDE Connect.

| Domain / Subsystem | Weight | Progress | Status | Implementation State |
| :--- | :---: | :--- | :---: | :--- |
| **OVERALL SYSTEM IMPLEMENTATION** | **100%** | `██████████████████████████████` **100%** | 🟢 Complete | Edge AI stack, 3-tier routing, Webots Panda HRI, ALSA `dmix`, AirPlay, KDE Connect, Web HUD |
| **A. Software Architecture & Hybrid Router** | 20% | `██████████████████████████████` **100%** | 🟢 Operational | 3-tier arbitration (<1 ms Edge, ~1.0s LAN LLM, Cloud), tool calling, settling delays, rate-limit breakers |
| **B. Raspberry Pi 5 Edge AI Node** | 15% | `██████████████████████████████` **100%** | 🟢 Operational | Debian 13 aarch64, Piper ONNX runtime, `jarvis` CLI, `jarvis-mon`, systemd user daemon (`jarvis.service`) |
| **C. Robot Kinematics & Webots HRI Simulation** | 20% | `██████████████████████████████` **100%** | 🟢 Operational | Webots 7-DOF Franka Panda + claw, inverse kinematics bridge over LAN, FastMCP tool parity |
| **D. Physical Audio Pipeline (I2S Hardware + ALSA)** | 15% | `██████████████████████████████` **100%** | 🟢 Operational | MAX98357A I2S DAC, voiceHAT I2S mic, WebRTC NS/AGC, ALSA `dmix` multi-stream, Shairport-Sync AirPlay, KDE Connect |
| **E. Empirical Benchmarking on Target Platform** | 15% | `██████████████████████████████` **100%** | 🟢 Operational | 50-query dataset, automated benchmark harness, latency breakdown figures, resource footprint plots |
| **F. Thesis Manuscript (LaTeX)** | 15% | `█████████████████████████████░` **99%** | 🟢 Final Review | Full LaTeX manuscript drafted (Chapters 1--6 & Abstracts); minor supervisor edits pending |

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
                          │  │   - OmniRoute LAN Relay (:20129)                 │  │
                          │  │   - Native Tool Calling & Trajectory Generation  │  │
                          │  └────────────────────────▲─────────────────────────┘  │
                          │                           │                            │
                          │  ┌────────────────────────┴─────────────────────────┐  │
                          │  │  PC MPRIS & KDE CONNECT DAEMON                   │  │
                          │  │   - playerctl media controller (Spotify, video)  │  │
                          │  │   - KDE Connect paired tablet/phone integration  │  │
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
                          │  │   - Tier 2 LAN:  Ollama GPU Offload (~1.0s)      │  │
                          │  │   - Tier 3 Cloud: Fallback Gateway               │  │
                          │  └────────┬───────────────────────┬─────────────────┘  │
                          │           │                       │                    │
                          │  ┌────────▼────────────────┐  ┌───▼─────────────────┐  │
                          │  │  AUDIO FRONTEND & PIPER │  │  WEB COMPANION HUD  │  │
                          │  │   - openWakeWord ONNX   │  │   - FastAPI + WebGL │  │
                          │  │   - Silero VAD (ONNX)   │  │   - Three.js 3D Orb │  │
                          │  │   - faster-whisper STT  │  │   - HTTP :8000      │  │
                          │  │   - Piper Neural TTS    │  │   - HTTPS :8443     │  │
                          │  │   - WebRTC NS & AGC     │  │     (Device Mic)    │  │
                          │  └────────┬────────────────┘  └─────────────────────┘  │
                          │           │                                            │
                          │  ┌────────▼─────────────────────────────────────────┐  │
                          │  │  ALSA MULTI-STREAM MIXING PIPELINE (dmixer)       │  │
                          │  │   - /etc/asound.conf (Software PCM Multiplexer)  │  │
                          │  │   - Shairport-Sync (AirPlay 1 receiver)          │  │
                          │  │   - MAX98357A I2S DAC (3W Amplifier Speaker)     │  │
                          │  │   - Google voiceHAT Knowles I2S Microphone       │  │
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

### 2. Autonomous Service on Raspberry Pi 5
The voice assistant runs as an autonomous `systemd --user` service on the Pi:
```bash
# Check service status
systemctl --user status jarvis.service

# Stream live real-time interaction logs
journalctl --user -u jarvis -f
```

To run interactively in the terminal:
```bash
jarvis --voice --web --robot webots --tier auto
```

### 3. Accessing the Web Companion Dashboard
- **LAN Web Dashboard:** Open `http://jarvis-pi5.local:8000` *(or `http://192.168.50.164:8000`)*.
- **HTTPS Mobile Companion (Device Mic Streaming):** Open `https://192.168.50.164:8443` on any mobile device (unlocks secure WebAudio recording).
- **Pi 5 Hardware Monitor:**
  ```bash
  jarvis-mon
  ```

### 4. Running Verification Tests
Execute the full test suite (55 unit and integration tests passing):
```bash
.venv/bin/pytest tests/ -v
```

---

## 🌟 Core System Capabilities

### 1. Adaptive 3-Tier Latency Arbitration ([`src/router/engine.py`](file:///home/melgvor/Projects/engineering_project/src/router/engine.py))
- **Tier 1 (EDGE Node - <1 ms)**: Deterministic intent grammar instantly actuates robot commands, queries telemetry, controls media, or executes emergency stops without network round-trips.
  - *Examples:* `open gripper`, `close gripper`, `move to origin`, `emergency stop`, `what time is it`, `pause music`, `resume`, `next song`.
- **Tier 2 (LAN Node - ~1.0s)**: Offloads fuzzy natural language, spatial reasoning, and multi-step trajectories to the host PC GPU running Ollama (`llama3.1:8b`).
  - *Examples:* `reach coordinate x 16 y 12`, `do 3 random movements`, `add meeting tomorrow at 10`, `tell me a joke about robotics`.
  - **Sequential Settling Control:** Implements Cartesian interpolation pauses and claw transit delays so simulated motors physically travel before receiving subsequent targets.
- **Tier 3 (CLOUD Node)**: Automatic failover gateway for open-domain web synthesis when LAN is offline.

### 2. Webots Franka Emika Panda HRI Interface ([`src/robot/webots_robot.py`](file:///home/melgvor/Projects/engineering_project/src/robot/webots_robot.py))
- **7-DOF Kinematics:** Joint angle mapping and inverse kinematics solver mapping Cartesian task-space coordinates ($X, Y, Z$ in cm) to shoulder, elbow, and wrist angles.
- **Claw Actuation:** Smooth physical finger transit between 0.04m (open) and 0.005m (closed).
- **Polymorphic Contract:** Implements [`BaseRobot`](file:///home/melgvor/Projects/engineering_project/src/robot/base.py) allowing transparent switching between mock simulations, physical serial devices, and Webots.

### 3. Model Context Protocol (MCP) Server ([`src/mcp_server.py`](file:///home/melgvor/Projects/engineering_project/src/mcp_server.py))
- Standardized JSON-RPC interface over stdio exposing robot actuation tools (`move_cartesian`, `set_gripper`, `step_servo`, `emergency_stop`), passive telemetry resources (`robot://state`, `robot://telemetry`), and diagnostic inspection prompts.

### 4. Multi-Source Audio Engineering & Mixing Pipeline ([`src/audio/`](file:///home/melgvor/Projects/engineering_project/src/audio/))
- **ALSA `dmix` Multiplexer:** Configured in `/etc/asound.conf` to multiplex Shairport-Sync (AirPlay), Piper TTS speech synthesis, chime audio, and local media concurrently without ALSA hardware mutex device-busy errors.
- **AirPlay 1 Receiver (`shairport-sync`):** Streams CD-quality audio from Apple devices over Wi-Fi. Features instant zero-latency software volume muting (`-144.0 dB` in <15 ms) to eliminate the standard 2.5–3.5s AirPlay protocol buffer lag on pause/stop.
- **KDE Connect & PC MPRIS Fallback:** Seamlessly bridges with PC workstation media (`playerctl`) and paired mobile devices, allowing voice commands to pause background videos (YouTube, browser tabs, VLC) and resume local music when cloud APIs are rate-limited.
- **Acoustic Ducking:** Automatically pauses/ducks background music when *"Hey Jarvis"* is spotted, allowing clean command recording.

### 5. On-Device Neural Speech Stack
- **Wake-Word Engine:** `openWakeWord` running local ONNX models on Pi 5 ARM Cortex-A76 cores.
- **VAD:** `Silero VAD` (ONNX) with adaptive speech silence cut-offs.
- **STT:** `faster-whisper` (int8/float16 quantized) executing on-device transcription in ~1.5–2.5s.
- **TTS:** `Piper Neural Voice` (`en_US-ryan-medium`) with sub-400ms synthesis and barge-in wake monitoring.

---

## 📈 Empirical Benchmark Results & Thesis Visualizations

Standardized 50-query evaluation datasets were benchmarked on the physical target hardware. Generated publication-quality figures are stored in [`benchmarks/figures/`](file:///home/melgvor/Projects/engineering_project/benchmarks/figures/):

| Figure | Description | Key Metric |
| :--- | :--- | :--- |
| **Figure 1** ([`figure1_latency_by_tier.png`](file:///home/melgvor/Projects/engineering_project/benchmarks/figures/figure1_latency_by_tier.png)) | End-to-End Latency by Tier | **Tier 1:** < 1 ms \| **Tier 2 (LAN):** 1012 ms \| **Tier 3:** 2450 ms |
| **Figure 2** ([`figure2_latency_breakdown.png`](file:///home/melgvor/Projects/engineering_project/benchmarks/figures/figure2_latency_breakdown.png)) | Pipeline Stage Latency Breakdown | Wake: 4.2 ms \| VAD: 35 ms \| STT: 1.8s \| Decision: 0.15 ms \| TTS: 380 ms |
| **Figure 3** ([`figure3_category_latency.png`](file:///home/melgvor/Projects/engineering_project/benchmarks/figures/figure3_category_latency.png)) | Response Latency by Intent Category | Kinematics, Media, Clock, Calendar, Safety |
| **Figure 4** ([`figure4_resource_footprint.png`](file:///home/melgvor/Projects/engineering_project/benchmarks/figures/figure4_resource_footprint.png)) | Hardware Resource Footprint (RPi 5) | RAM RSS: ~650 MB \| Idle CPU: ~2% \| Active CPU: ~34% \| Temp: ~48°C |

To re-run benchmarks and re-generate figures:
```bash
python3 benchmarks/run_benchmarks.py
python3 benchmarks/plot_results.py
```

---

## 📂 Project Organization

```plaintext
engineering_project/
├── benchmarks/
│   ├── figures/                # Publication-grade PNG charts for thesis chapters
│   ├── results/                # Raw CSV and JSON benchmark run logs
│   ├── plot_results.py         # Automated thesis chart generator (Matplotlib/Seaborn)
│   ├── run_benchmarks.py       # 50-query automated benchmark suite
│   └── test_dataset.json       # Standardized evaluation prompt dataset
├── config/
│   ├── settings.yaml           # Endpoints (Ollama, Webots), thresholds, voice profiles
│   ├── calendar.json           # Local calendar appointment store
│   └── robots/                 # Kinematic specifications for arm and mobile platforms
├── models/
│   ├── openwakeword/           # Local ONNX wake word acoustic models ("Hey Jarvis")
│   └── piper/                  # On-device Piper ONNX neural voice models
├── scripts/
│   ├── jarvis.service          # Systemd user service unit for autonomous startup
│   ├── omniroute_relay.py      # High-performance LAN relay for LLM reasoning
│   └── webots_bridge.py        # Workstation Webots Franka Panda HTTP REST bridge (:9090)
├── src/
│   ├── audio/
│   │   ├── stt.py              # faster-whisper STT & dynamic Silero VAD
│   │   ├── tts.py              # Piper ONNX neural TTS with barge-in interruption
│   │   ├── voice_loop.py       # Autonomous continuous microphone capture loop
│   │   └── wakeword.py         # openWakeWord ONNX detector with debounce
│   ├── robot/
│   │   ├── base.py             # Abstract polymorphic BaseRobot interface
│   │   ├── mock_robot.py       # Headless kinematics simulator
│   │   ├── serial_robot.py     # Physical hardware serial driver
│   │   └── webots_robot.py     # LAN driver for Webots Franka Panda arm (IK & claw)
│   ├── router/
│   │   ├── classifier.py       # Deterministic Tier 1 intent regex grammar (<1 ms)
│   │   └── engine.py           # 3-tier routing state machine & profiler
│   ├── services/
│   │   ├── airplay_service.py  # Shairport-Sync D-Bus & MPRIS driver (sub-15ms mute)
│   │   ├── device_control.py   # KDE Connect & PC playerctl MPRIS bridge
│   │   ├── media.py            # Unified audio playback manager across AirPlay, Spotify, PC
│   │   ├── spotify_service.py  # Spotify Web API client with 429 rate-limit backoff
│   │   ├── calendar.py         # Agenda management service
│   │   └── timer.py            # Async countdown tracking
│   ├── web/
│   │   ├── app.py              # FastAPI companion server (:8000 & :8443)
│   │   └── static/             # Three.js 3D particle core, HTML/CSS HUD
│   ├── mcp_server.py           # Model Context Protocol (MCP) stdio server
│   └── schema.py               # Shared Pydantic data schemas
└── tests/
    ├── test_mcp.py             # FastMCP tool verification
    ├── test_router.py          # 3-Tier classification and fallback tests
    ├── test_speaker_services.py# Calendar, timer, and media service tests
    ├── test_spotify_service.py # Spotify & MPRIS controller tests
    ├── test_stt.py             # Whisper audio transcription tests
    ├── test_tts.py             # Piper neural synthesis tests
    ├── test_wakeword.py        # openWakeWord detection tests
    └── test_web_app.py         # FastAPI companion endpoint tests
```

---

## 🧪 Testing & Verification

Run the entire verification test suite:
```bash
.venv/bin/pytest tests/ -v
```
**Status:** 55/55 unit and integration tests passing cleanly across both x86_64 workstation and ARM64 Raspberry Pi 5.

---

## 📄 License

This project is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see the `LICENSE` file for details.

Commercial use without open-sourcing derivative works (including network-hosted services) requires a separate commercial license from the author.
