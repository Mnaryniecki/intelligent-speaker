# Autonomous Voice Assistant in IoT & Edge AI for Human-Robot Interaction (HRI)

**Engineering Diploma Thesis Project**  
- **Author:** Mateusz Naryniecki  
- **Degree Program:** Electronic and Computer Engineering (ECE)  
- **Faculty:** Faculty of Electronics, Photonics and Microsystems (W12), Wrocław University of Science and Technology (Politechnika Wrocławska)  
- **Supervisor:** dr inż. Krzysztof Arent  
- **Seminar Leader:** prof. dr hab. inż. Krzysztof Abramski  
- **Official APD Topic:** *Design and implementation of an autonomous voice assistant within IoT and Edge AI architecture supporting human-robot interaction*  

---

## 🔒 CRITICAL: Copyright, Academic Safeguards & Anti-Plagiarism (JSA) Strategy

> [!WARNING]
> ### DO NOT MAKE THIS REPOSITORY PUBLIC BEFORE GRADUATION / DEFENSE
> In Poland, all diploma theses submitted to **APD** are processed through **JSA (Jednolity System Antyplagiatowy)**. 
> 
> JSA actively indexes all public web content, including public GitHub repositories, open-access papers, and web archives.
> - **If your thesis text or LaTeX files are public on GitHub**, JSA will flag a high **PRP (Procentowy Rozmiar Podobieństwa)** against your own repository, triggering automatic plagiarism warnings and administrative review.
> - **Pre-publication / Prior Art Issues:** Publishing your complete paper or proprietary code before the official defense can compromise intellectual property rights, patentability, or violate faculty submission rules.

### 🛡️ Core Rules to Safeguard Your Work
1. **Repository Visibility:** This repository **MUST** remain strictly **`Private`** on GitHub.
2. **Separation of Concerns (Code vs. Paper):**
   - Keep software source code and the actual LaTeX thesis text cleanly segregated.
   - Even if the software repository is eventually made public *after* defense, the thesis text (`thesis/` or LaTeX documents) should remain in a dedicated private archive or `.gitignore`.
3. **No PDF or TeX in Public Web Crawlers:** Never host pre-defense PDFs or drafts on publicly indexable pages.

---

## 👤 Switching GitHub Accounts & Git Identity Safeguard

If you need to switch or isolate your GitHub account (e.g., separating university/diploma work from personal/public accounts) or prevent accidental commits under the wrong identity, follow these practices:

### 1. Per-Repository Identity (Local Git Config)
Do **not** rely solely on `--global` if switching between different personas. Inside this project directory:
```bash
git config user.name "Your Preferred Name"
git config user.email "your_university_or_private_email@example.com"
```
Verify with:
```bash
git config --local --list
```

### 2. Multi-Account SSH Configuration (`~/.ssh/config`)
To route Git operations to the correct GitHub account automatically without credentials colliding:
```ssh-config
# Personal Account
Host github.com
    HostName github.com
    User git
    IdentityFile ~/.ssh/id_rsa_personal

# Academic / Private Thesis Account
Host github-thesis
    HostName github.com
    User git
    IdentityFile ~/.ssh/id_ed25519_thesis
```
When cloning or setting your remote, use the custom host alias:
```bash
git remote set-url origin git@github-thesis:your-username/engineering-project.git
```

---

## ⚡ Accelerated Project Strategy ("Rush Plan")

> **Core Philosophy:** **Decouple and Freeze Hardware Early.**  
> Physical hardware issues (wiring, flaky sensors, power delivery) are the #1 source of thesis delays. Since the hardware baseline is defined (Raspberry Pi 5 + USB/I2S mic/speaker + serial/GPIO interfaces), we **abstract and mock the hardware interfaces** so all software, routing logic, benchmarking, and thesis writing can proceed at maximum speed without hardware bottlenecks.

```
                    ┌────────────────────────────────────────────────────────┐
                    │                   AUDIO FRONTEND                       │
                    │   openWakeWord (Local) ──> faster-whisper STT (Local)  │
                    │   (Tested headlessly / USB-C headset / I2S modules)    │
                    └───────────────────────────┬────────────────────────────┘
                                                │
                                                ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                             HYBRID ADAPTIVE QUERY ROUTER (FASTAPI / PY)                         │
│                                                                                                  │
│   ┌───────────────────────────┐  ┌───────────────────────────┐  ┌───────────────────────────┐   │
│   │     TIER 1: EDGE NODE     │  │   TIER 2: LAN SERVER PC   │  │   TIER 3: CLOUD FALLBACK  │   │
│   │      (Raspberry Pi 5)     │  │     (Ollama / Local GPU)  │  │        (Cloud API)        │   │
│   │  - Regex / Micro-LLM      │  │  - Medium LLM (e.g. 14B)  │  │  - Complex / Web fallback │   │
│   │  - Deterministic commands │  │  - Intermediate reasoning  │  │  - High latency tolerance │   │
│   │  - Latency: <150 ms       │  │  - Latency: 400-900 ms     │  │  - Latency: >1200 ms      │   │
│   └─────────────┬─────────────┘  └─────────────┬─────────────┘  └─────────────┬─────────────┘   │
└─────────────────┼──────────────────────────────┼──────────────────────────────┼──────────────────┘
                  ▼                              ▼                              ▼
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                  ACTUATION & RESPONSE LAYER                                      │
│                                                                                                  │
│   ┌──────────────────────────────────────────────┐  ┌────────────────────────────────────────┐   │
│   │       RASPBERRY PI 5 (Edge AI Master)        │  │    ESP32-C3 SUPERMINI (RTOS Worker)    │   │
│   │  - Fast Speech Synthesis (Piper / Qwen-TTS)  │  │  - OS: FreeRTOS (ESP-IDF/PlatformIO)   │   │
│   │  - Optional: PREEMPT_RT Real-Time Linux      │◄─┼─►- 12-bit ADC (analog sensor readings) │   │
│   │  - Hybrid Router & Latency/RAM Profiler      │  │  - Jitter-free hardware PWM servos     │   │
│   │  - Serial Link: USB-CDC / UART @ 115200 baud │  │  - Real-time diagnostic telemetry log  │   │
│   └──────────────────────────────────────────────┘  └────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

### 🎙️ Audio Hardware & Interfacing Strategy (Solving the 0 ADC / 0 DAC Issue)
* **Immediate Testing:** Use existing USB-C headset on the Raspberry Pi 5 via a simple **passive USB-A to USB-C adapter**, or test headlessly on PC with `.wav` files.
* **Final Robot Hardware (Pin-Based / Compact):**
  * **Microphone (Audio IN):** `INMP441` (I2S MEMS microphone with internal ADC, 5 DuPont pin wires to RPi GPIO).
  * **Speaker (Audio OUT):** `MAX98357A` (I2S Class-D DAC + 3W Amplifier, 4 DuPont pin wires to RPi GPIO).

---

### ⚡ Edge Real-Time Co-Processor: ESP32-C3 SuperMini (FreeRTOS)
To solve the lack of ADC pins on the Pi 5 and prevent Linux OS task scheduling jitter on servos:
* **Division of Labor:** RPi 5 handles heavy Edge AI; the ultra-compact ESP32-C3 SuperMini runs **FreeRTOS** as a hard real-time I/O worker.
* **Telemetry & Diagnostics:** The ESP32 streams periodic diagnostics over serial (`[STATUS] Servo: 90deg | ADC: 2.1V | Current: 0.8A`). The voice assistant parses this stream when asked for robot health status.

---

## 📅 High-Velocity Roadmap (5 Phases)

### 🚀 Phase 1: Software Architecture & Environment Skeleton (Days 1–5)
- [x] Initialize modular Python project with `pyproject.toml` or `requirements.txt`.
- [x] Create mock abstractions for all hardware components:
  - `actuators/mock_actuator.py` vs `actuators/gpio_servo.py`
  - `diagnostics/mock_serial.py` vs `diagnostics/serial_monitor.py`
- [x] Implement standardized unified I/O message envelope:
  ```json
  {
    "query_id": "uuid",
    "timestamp": 1729000000.0,
    "transcription": "turn servo 90 degrees",
    "tier_selected": "edge",
    "routing_reason": "deterministic_intent_match",
    "execution_time_ms": 112.4
  }
  ```

### 🧠 Phase 2: Audio & Speech Processing Pipeline (Days 6–12)
- [ ] **Wake-Word Spotting:** Integrate `openWakeWord` (ultra-low CPU overhead on RPi 5).
- [ ] **STT (Speech-to-Text):** Configure `faster-whisper` (`tiny.en` / `base.en`) with int8 quantization.
- [ ] **TTS (Text-to-Speech):** Integrate `Piper TTS` for instant offline voice playback on RPi 5 (<100ms latency) alongside LAN `Qwen3-TTS`.
- [ ] Create automated headless test suite: Feed pre-recorded audio WAV files directly to verify transcriptions and response generations headlessly.

### 🔀 Phase 3: The 3-Tier Hybrid Query Router (Days 13–20)
- [ ] **Tier 1 (Edge Node):** Rule-based / deterministic intent extraction for immediate actuator & diagnostic commands (latency budget < 200ms).
- [ ] **Tier 2 (LAN PC / Ollama):** Network offloading to desktop GPU (e.g., `qwen2.5-coder:14b` or `phi-3`) over HTTP/WebSockets for conversational or reasoning commands.
- [ ] **Tier 3 (Cloud Fallback):** Remote API connector for queries requiring world knowledge.
- [ ] **Fallback Logic:** If LAN is unreachable, gracefully degrade to Edge-only mode with audible status indication.

### 📊 Phase 4: Automated Benchmarking Suite (Days 21–27)
*This phase generates all empirical data, plots, and tables required for the thesis!*
- [ ] **Latency Profiling:** Automatic recording of:
  - Time-to-First-Token (TTFT)
  - STT duration vs. audio length
  - Router decision overhead
  - Total end-to-end voice-to-action latency
- [ ] **Resource Monitoring Script:** Background daemon logging CPU %, RAM usage, temperature, and power consumption across Edge and LAN.
- [ ] **Automated Benchmark Runner:** A single script that executes a dataset of 50 test utterances across all 3 tiers and outputs clean CSV/Pandas files and Matplotlib/Seaborn figures ready for the LaTeX document.

### ✍️ Phase 5: Fast-Track Thesis Writing (Parallel & Days 28+)
Map every thesis chapter directly to implemented code and benchmark graphs:
- **Chapter 1: Introduction & Goals** (Scope, thesis card requirements, research vs. engineering aspects).
- **Chapter 2: State of the Art & Literature** (Whisper, llama.cpp, edge SLMs like Phi-3, HRI cobot standards).
- **Chapter 3: System Design & Architecture** (Hardware topology, 3-tier routing algorithm, message protocols).
- **Chapter 4: Implementation** (Edge node software, LAN Ollama server, actuator/diagnostic drivers).
- **Chapter 5: Experimental Results & Benchmarks** (The automated benchmark charts, latency comparison, edge vs. cloud trade-offs).
- **Chapter 6: Conclusions & Future Work** (Summary of achievements, limitations, HRI real-world applicability).

---

## 📂 Project Structure (Conceptual Reference)

> **Development Note:** Code and folder organization should be created **organically while writing**, rather than having a pre-built empty folder tree forced upfront. The diagram below represents the conceptual grouping of functionality:
engineering_project/
├── README.md                      # This plan & technical blueprint
├── .gitignore                     # Rigorous exclusions (prevent IP/data leakage)
├── config/
│   ├── settings.yaml              # Network IPs, tier thresholds, model configs
│   └── commands.json              # Direct local HRI intent grammar
├── src/
│   ├── audio/
│   │   ├── wake_word.py           # openWakeWord listener
│   │   ├── stt.py                 # faster-whisper wrapper
│   │   └── tts.py                 # Piper TTS & network voice client
│   ├── router/
│   │   ├── hybrid_router.py       # 3-tier arbitration logic
│   │   ├── intent_classifier.py   # Fast edge intent parser
│   │   └── lan_client.py          # Client connector to LAN Ollama
│   ├── actuators/
│   │   ├── base.py                # Abstract actuator interface
│   │   ├── mock_actuator.py       # Hardware-free testing driver
│   │   └── gpio_servo.py          # Physical RPi GPIO servo driver
│   ├── diagnostics/
│   │   ├── serial_monitor.py      # Serial log analyzer
│   │   └── mock_serial.py         # Mock serial stream for tests
│   └── utils/
│       ├── metrics.py             # Latency & resource profiler
│       └── logger.py
├── benchmarks/
│   ├── test_prompts.json          # Standardized benchmark query set
│   ├── run_benchmarks.py          # Automated benchmark runner
│   └── plot_results.py            # Generates publication-ready figures for thesis
├── tests/
│   ├── test_router.py
│   └── test_audio_pipeline.py
└── thesis/                        # LaTeX thesis document (strictly private!)
    ├── main.tex
    ├── chapters/
    ├── figures/
    └── references.bib
```

---

## 🛠️ Next Immediate Steps
1. Initialize Git repository with private visibility.
2. Configure local Git identity (`user.name` and `user.email`).
3. Set up Python virtual environment and core dependencies (`requirements.txt`).
4. Build the Mock Actuator & Router skeleton so full end-to-end pipeline can run on PC immediately.
