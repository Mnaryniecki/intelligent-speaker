/**
 * J.A.R.V.I.S. Dual-Layer Audio-Reactive Point Cloud Orb & Dashboard Controller.
 * Features:
 * - Three.js WebGL particle sphere:
 *   - Outer Layer: 3D point cloud rippling and deforming to voice frequencies.
 *   - Inner Layer: Static, rotating concentric core with state-dependent rotation speeds:
 *     * Idle: Normal rotation
 *     * Listening: Slower rotation
 *     * Processing / Routing: Rapid rotation
 * - Web Audio API AnalyserNode integration for real-time microphone displacement.
 * - Textbox & Speech recognition inputs routed to FastAPI /api/query.
 * - Live Spotify & Robot Telemetry polling.
 */

// Global System State: 'idle' | 'listening' | 'processing' | 'speaking'
let systemState = 'idle';

// ============================================================================
// 1. THREE.JS DUAL-LAYER J.A.R.V.I.S. POINT CLOUD ORB
// ============================================================================
const container = document.getElementById('canvas-container');

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(55, window.innerWidth / window.innerHeight, 0.1, 1000);
camera.position.z = 7.5;

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
container.appendChild(renderer.domElement);

// --- A. OUTER POINT CLOUD LAYER (Voice-Reactive) ---
const outerRadius = 2.4;
const outerGeometry = new THREE.IcosahedronGeometry(outerRadius, 14);
const outerVertexCount = outerGeometry.attributes.position.count;

// Store original base positions for harmonic sine/audio displacement
const outerOriginalPositions = new Float32Array(outerGeometry.attributes.position.array);

const outerMaterial = new THREE.PointsMaterial({
  color: 0x00f0ff,
  size: 0.038,
  transparent: true,
  opacity: 0.85,
  blending: THREE.AdditiveBlending
});

const outerOrb = new THREE.Points(outerGeometry, outerMaterial);
scene.add(outerOrb);

// --- B. INNER CORE LAYER (Static, Non-Audio-Reactive, Speed-Modulated) ---
const innerRadius = 1.15;
const innerGeometry = new THREE.IcosahedronGeometry(innerRadius, 6);
const innerMaterial = new THREE.PointsMaterial({
  color: 0x00b8d4,
  size: 0.045,
  transparent: true,
  opacity: 0.95,
  blending: THREE.AdditiveBlending
});

const innerCore = new THREE.Points(innerGeometry, innerMaterial);
scene.add(innerCore);

// Add subtle inner glowing ring
const ringGeometry = new THREE.RingGeometry(1.05, 1.12, 64);
const ringMaterial = new THREE.MeshBasicMaterial({
  color: 0x00f0ff,
  side: THREE.DoubleSide,
  transparent: true,
  opacity: 0.35,
  wireframe: true
});
const innerRing = new THREE.Mesh(ringGeometry, ringMaterial);
innerCore.add(innerRing);

// Handle window resizing
window.addEventListener('resize', () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
});

// ============================================================================
// 2. WEB AUDIO API ANALYSER (Microphone Reactivity)
// ============================================================================
let audioCtx = null;
let analyser = null;
let micStream = null;
let freqData = new Uint8Array(64);
let audioLevel = 0.0;

async function setupAudioAnalyser() {
  if (audioCtx) return;
  try {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    analyser = audioCtx.createAnalyser();
    analyser.fftSize = 128;
    freqData = new Uint8Array(analyser.frequencyBinCount);

    micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const source = audioCtx.createMediaStreamSource(micStream);
    source.connect(analyser);
    console.log("🎤 Web Audio Analyser connected.");
  } catch (err) {
    console.warn("Microphone access not granted or unavailable for audio analyser:", err);
  }
}

// ============================================================================
// 3. ANIMATION & RENDER LOOP
// ============================================================================
let clock = new THREE.Clock();

function animate() {
  requestAnimationFrame(animate);

  const elapsedTime = clock.getElapsedTime();

  // 1. Sample Audio Frequencies
  let avgAudio = 0;
  if (analyser) {
    analyser.getByteFrequencyData(freqData);
    let sum = 0;
    for (let i = 0; i < freqData.length; i++) {
      sum += freqData[i];
    }
    avgAudio = sum / freqData.length / 255.0; // Normalized 0.0 to 1.0
  }

  // Smooth lerp of audio level
  audioLevel += (avgAudio - audioLevel) * 0.25;

  // 2. Outer Orb Animation (Idle harmonic breathing + Audio Rippling)
  const posAttr = outerOrb.geometry.attributes.position;
  const positions = posAttr.array;

  for (let i = 0; i < outerVertexCount; i++) {
    const idx = i * 3;
    const ox = outerOriginalPositions[idx];
    const oy = outerOriginalPositions[idx + 1];
    const oz = outerOriginalPositions[idx + 2];

    // Compute base radius length
    const len = Math.sqrt(ox * ox + oy * oy + oz * oz);

    // Harmonic procedural breathing
    const wave = Math.sin(len * 4.0 - elapsedTime * 2.5 + ox * 2.0) * 0.05;

    // Audio-reactive displacement
    const audioDisplacement = audioLevel * 0.65 * (1.0 + Math.sin(oz * 3.0 + elapsedTime * 6.0));

    const scale = 1.0 + (wave + audioDisplacement) / len;

    positions[idx] = ox * scale;
    positions[idx + 1] = oy * scale;
    positions[idx + 2] = oz * scale;
  }
  posAttr.needsUpdate = true;

  // Outer Orb Rotation
  outerOrb.rotation.y = elapsedTime * 0.12;
  outerOrb.rotation.x = Math.sin(elapsedTime * 0.08) * 0.15;

  // 3. Inner Core Animation (State-dependent rotation speeds)
  let innerSpeed = 0.02; // Normal idle speed
  if (systemState === 'listening') {
    innerSpeed = 0.005;  // Rotates slower when listening
  } else if (systemState === 'processing') {
    innerSpeed = 0.09;   // Rotates faster when processing queries
  } else if (systemState === 'speaking') {
    innerSpeed = 0.035;
  }

  innerCore.rotation.y += innerSpeed;
  innerCore.rotation.z += innerSpeed * 0.6;

  renderer.render(scene, camera);
}

animate();

// ============================================================================
// 4. SPEECH RECOGNITION & QUERY DISPATCH
// ============================================================================
const micBtn = document.getElementById('mic-btn');
const queryInput = document.getElementById('query-input');
const sendBtn = document.getElementById('send-btn');
const responseText = document.getElementById('ai-response-text');
const systemStateLabel = document.getElementById('system-state-label');

let recognition = null;
let isListening = false;
let autoStopTimer = null;

// Initialize Web Speech API if supported by the browser
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (SpeechRecognition) {
  recognition = new SpeechRecognition();
  recognition.continuous = false;
  recognition.interimResults = false;
  recognition.lang = 'en-US';

  recognition.onstart = () => {
    isListening = true;
    systemState = 'listening';
    micBtn.classList.add('listening');
    systemStateLabel.textContent = 'LISTENING... (Click to stop)';
    responseText.textContent = "Listening to your voice...";

    // Safety timeout: automatically stop listening after 6 seconds of silence
    clearTimeout(autoStopTimer);
    autoStopTimer = setTimeout(() => {
      if (isListening) {
        console.log("Auto-stopping listener after timeout.");
        stopListening();
      }
    }, 6000);
  };

  recognition.onresult = (event) => {
    clearTimeout(autoStopTimer);
    const transcript = event.results[0][0].transcript;
    queryInput.value = transcript;
    stopListening();
    executeUserQuery(transcript);
  };

  recognition.onerror = (event) => {
    console.warn("Speech recognition error:", event.error);
    clearTimeout(autoStopTimer);
    stopListening();
    if (event.error !== 'no-speech') {
      responseText.textContent = `Mic note: ${event.error}. You can also type in the textbox.`;
    }
  };

  recognition.onend = () => {
    clearTimeout(autoStopTimer);
    stopListening();
  };
}

function startListening() {
  setupAudioAnalyser();
  if (recognition) {
    try {
      recognition.start();
    } catch (e) {
      console.warn("Could not start recognition:", e);
      stopListening();
    }
  } else {
    // Browser does not support Web Speech API (e.g. Firefox or Linux Chromium)
    responseText.textContent = "Voice STT is not supported in this browser. Please type in the textbox or use Chrome.";
    systemStateLabel.textContent = "TYPE IN TEXTBOX";
    setTimeout(() => {
      systemStateLabel.textContent = "SYSTEM ONLINE";
    }, 3000);
  }
}

function stopListening() {
  clearTimeout(autoStopTimer);
  isListening = false;
  if (recognition) {
    try {
      recognition.stop();
    } catch (e) {}
  }
  if (systemState === 'listening') {
    systemState = 'idle';
  }
  micBtn.classList.remove('listening');
  systemStateLabel.textContent = 'SYSTEM ONLINE';
}

micBtn.addEventListener('click', () => {
  if (isListening) {
    stopListening();
  } else {
    startListening();
  }
});

// Textbox query dispatch
queryInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    const q = queryInput.value.trim();
    if (q) executeUserQuery(q);
  }
});

sendBtn.addEventListener('click', () => {
  const q = queryInput.value.trim();
  if (q) executeUserQuery(q);
});

async function executeUserQuery(query) {
  systemState = 'processing';
  systemStateLabel.textContent = 'REASONING & ROUTING...';
  responseText.textContent = `Processing: "${query}"...`;

  try {
    const res = await fetch('/api/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: query })
    });

    const data = await res.json();

    systemState = 'speaking';
    systemStateLabel.textContent = 'DISPATCH COMPLETED';
    responseText.textContent = data.response_text || "Query executed.";

    // Update 3-Tier Latency Card
    document.getElementById('tier-badge').textContent = data.selected_tier || 'EDGE';
    document.getElementById('tier-reason').textContent = data.routing_reason || '';
    document.getElementById('lat-total').textContent = `${data.total_latency_ms} ms`;
    document.getElementById('lat-routing').textContent = `${data.routing_latency_ms} ms`;
    document.getElementById('lat-inference').textContent = `${data.inference_latency_ms} ms`;

    // Tier badge color coding
    const badge = document.getElementById('tier-badge');
    if (data.selected_tier === 'EDGE') {
      badge.style.background = '#00f0ff';
      badge.style.color = '#000';
    } else if (data.selected_tier === 'LAN') {
      badge.style.background = '#00ff88';
      badge.style.color = '#000';
    } else {
      badge.style.background = '#ffb300';
      badge.style.color = '#000';
    }

    // Refresh telemetry and media HUD
    updateTelemetry(data.state, data.telemetry);
    updateMedia(data.media);

    queryInput.value = '';

    // Revert state to idle after speech display
    setTimeout(() => {
      systemState = 'idle';
      systemStateLabel.textContent = 'SYSTEM ONLINE';
    }, 3500);

  } catch (err) {
    systemState = 'idle';
    systemStateLabel.textContent = 'SYSTEM READY';
    responseText.textContent = `Error executing query: ${err.message}`;
  }
}

// ============================================================================
// 5. HUD TELEMETRY & MEDIA UPDATERS
// ============================================================================
function updateTelemetry(state, telemetry) {
  if (state && state.cartesian_pose) {
    const p = state.cartesian_pose;
    document.getElementById('robot-pose').textContent = `X: ${p.x.toFixed(1)} cm | Y: ${p.y.toFixed(1)} cm`;
  } else if (state && state.mobile_pose) {
    const p = state.mobile_pose;
    document.getElementById('robot-pose').textContent = `X: ${p.x.toFixed(1)} | Y: ${p.y.toFixed(1)} | θ: ${p.theta_deg.toFixed(1)}°`;
  }

  if (telemetry) {
    document.getElementById('robot-battery').textContent = `${telemetry.battery_percent}%`;
    document.getElementById('robot-current').textContent = `${telemetry.motor_current_a} A`;
  }

  if (state && state.pwm_channels) {
    const ch = state.pwm_channels;
    const jointsDiv = document.getElementById('joints-display');
    jointsDiv.innerHTML = Object.entries(ch)
      .map(([k, v]) => `<span>J${k}: ${Number(v).toFixed(0)}°</span>`)
      .join('');
  }
}

function updateMedia(media) {
  if (!media) return;
  document.getElementById('media-track').textContent = media.current_track || 'Daily Ambient Radio';
  document.getElementById('media-artist').textContent = media.is_radio ? 'Spotify Dynamic Radio' : (media.current_artist || 'Local Stream');
  
  const playBtn = document.getElementById('media-toggle');
  if (media.status === 'PLAYING') {
    playBtn.innerHTML = '&#10074;&#10074;'; // Pause icon
  } else {
    playBtn.innerHTML = '&#9658;'; // Play icon
  }
}

// Media Controls Event Listeners
document.getElementById('media-toggle').addEventListener('click', async () => {
  try {
    const res = await fetch('/api/media/toggle', { method: 'POST' });
    const data = await res.json();
    fetchState();
  } catch (e) {}
});

const volSlider = document.getElementById('media-vol');
volSlider.addEventListener('input', async (e) => {
  const val = e.target.value;
  document.getElementById('vol-label').textContent = `${val}%`;
  try {
    await fetch('/api/media/volume', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ level: parseInt(val) })
    });
  } catch (e) {}
});

// Periodic State Polling (every 3 seconds)
async function fetchState() {
  try {
    const res = await fetch('/api/state');
    const data = await res.json();
    updateTelemetry(data.state, data.telemetry);
    updateMedia(data.media);
    if (data.robot_type) {
      document.getElementById('robot-platform').textContent = data.robot_type.toUpperCase();
    }
  } catch (e) {}
}

fetchState();
setInterval(fetchState, 3000);
