/**
 * J.A.R.V.I.S. Sci-Fi Companion Dashboard & Dual-Layer 3D Point-Cloud Orb.
 *
 * Architecture Highlights:
 * 1. Dual-Layer Three.js WebGL Hologram:
 *    - Outer Layer: Point-cloud sphere rippling and deforming ONLY to assistant TTS speech.
 *    - Inner Layer: Static concentric core rotating at state-dependent speeds:
 *      * Idle: Normal speed (0.02)
 *      * Listening: Slow speed (0.005)
 *      * Processing: Rapid speed (0.09)
 *      * Speaking: Moderate speed (0.035)
 *    - Audio Reactivity: Strictly decoupled from user mic (mic does NOT deform the orb).
 * 2. Cross-Browser Voice Pipeline (Zen, Brave, Firefox, Chrome):
 *    - Uses standard HTML5 MediaRecorder API.
 *    - Transcribes via local faster-whisper on backend (/api/query_audio).
 * 3. Text-to-Speech (TTS):
 *    - Native SpeechSynthesis with Zen/Firefox garbage-collection protection.
 * 4. Hybrid Routing Telemetry & Spotify HUD.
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

const isKioskMode = new URLSearchParams(window.location.search).get('kiosk') === '1';

const renderer = new THREE.WebGLRenderer({ antialias: !isKioskMode, alpha: true, powerPreference: 'high-performance' });
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.setPixelRatio(isKioskMode ? 1 : Math.min(window.devicePixelRatio, 2));
container.appendChild(renderer.domElement);

// --- A. OUTER POINT CLOUD LAYER (Reacts ONLY to TTS Speech) ---
const outerRadius = 2.4;
const outerGeometry = new THREE.IcosahedronGeometry(outerRadius, isKioskMode ? 9 : 14);
const outerVertexCount = outerGeometry.attributes.position.count;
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

// Subtle inner glowing ring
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

// Handle window resizing & responsive 3D Orb camera
function updateCameraViewport() {
  camera.aspect = window.innerWidth / window.innerHeight;
  if (window.innerWidth <= 600) {
    camera.position.z = 10.5; // compact orb on mobile portrait
  } else if (window.innerWidth <= 900) {
    camera.position.z = 9.0;
  } else {
    camera.position.z = 7.5;
  }
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
}
updateCameraViewport();
window.addEventListener('resize', updateCameraViewport);

// ============================================================================
// 2. ANIMATION & RENDER LOOP (TTS-Reactive Displacement Only)
// ============================================================================
// Web Audio Analyser for Neural Audio Speech Playback
let ttsAudioCtx = null;
let ttsAnalyser = null;
let ttsSource = null;
let ttsFreqData = new Uint8Array(64);

function ensureTtsAudioContext(audioEl) {
  try {
    if (!ttsAudioCtx) {
      ttsAudioCtx = new (window.AudioContext || window.webkitAudioContext)();
      ttsAnalyser = ttsAudioCtx.createAnalyser();
      ttsAnalyser.fftSize = 128;
      ttsFreqData = new Uint8Array(ttsAnalyser.frequencyBinCount);
    }
    if (ttsAudioCtx.state === 'suspended') {
      ttsAudioCtx.resume();
    }
    if (!audioEl._attachedSource && ttsAudioCtx) {
      ttsSource = ttsAudioCtx.createMediaElementSource(audioEl);
      ttsSource.connect(ttsAnalyser);
      ttsAnalyser.connect(ttsAudioCtx.destination);
      audioEl._attachedSource = true;
    }
  } catch (err) {
    console.warn("MediaElementSource notice:", err);
  }
}

let clock = new THREE.Clock();
let isSpeaking = false;
let ttsIntensity = 0.0;

function animate() {
  requestAnimationFrame(animate);

  const elapsedTime = clock.getElapsedTime();

  // 1. Sample real neural audio output if available
  let realAudioVolume = 0.0;
  if (isSpeaking && ttsAnalyser) {
    ttsAnalyser.getByteFrequencyData(ttsFreqData);
    let sum = 0;
    for (let i = 0; i < ttsFreqData.length; i++) {
      sum += ttsFreqData[i];
    }
    realAudioVolume = sum / (ttsFreqData.length * 255.0);
  }

  // 2. Modulate TTS intensity envelope (Reacts ONLY during audible assistant speech)
  if (isSpeaking) {
    if (realAudioVolume > 0.015) {
      // Deforms in real-time to the physical audio waveform
      const targetIntensity = Math.min(1.15, realAudioVolume * 2.4);
      ttsIntensity += (targetIntensity - ttsIntensity) * 0.35;
    } else {
      // During pauses between sentences or when speech hasn't articulated,
      // quickly relax back to zero so the orb rests during pauses!
      ttsIntensity += (0.0 - ttsIntensity) * 0.28;
      if (ttsIntensity < 0.001) ttsIntensity = 0.0;
    }
  } else {
    // Smoothly decay to zero when silent
    ttsIntensity += (0.0 - ttsIntensity) * 0.15;
    if (ttsIntensity < 0.001) ttsIntensity = 0.0;
  }

  // 3. Outer Orb Vertex Displacement (Breathing + Audible Voice Waves)
  const posAttr = outerOrb.geometry.attributes.position;
  const positions = posAttr.array;

  // Dynamic color interpolation based on system state
  const targetOuterColors = {
    idle: new THREE.Color(0x00f0ff),
    listening: new THREE.Color(0xffb300),
    processing: new THREE.Color(0x00ffff),
    speaking: new THREE.Color(0xbd00ff)
  };
  const targetInnerColors = {
    idle: new THREE.Color(0x00b8d4),
    listening: new THREE.Color(0xff8f00),
    processing: new THREE.Color(0x0091ea),
    speaking: new THREE.Color(0x7b1fa2)
  };
  const curOuter = targetOuterColors[systemState] || targetOuterColors.idle;
  const curInner = targetInnerColors[systemState] || targetInnerColors.idle;
  outerMaterial.color.lerp(curOuter, 0.08);
  innerMaterial.color.lerp(curInner, 0.08);

  for (let i = 0; i < outerVertexCount; i++) {
    const idx = i * 3;
    const ox = outerOriginalPositions[idx];
    const oy = outerOriginalPositions[idx + 1];
    const oz = outerOriginalPositions[idx + 2];

    const len = Math.sqrt(ox * ox + oy * oy + oz * oz);

    // Gentle idle harmonic breathing
    const breathingWave = Math.sin(len * 4.0 - elapsedTime * 2.5 + ox * 2.0) * 0.05;

    // TTS speech-only displacement (zero mic influence, rests during pauses)
    const ttsWave = ttsIntensity * 0.75 * (1.0 + Math.sin(oz * 4.5 + elapsedTime * 8.0) * 0.6);

    // Attentive golden pulse when actively listening for voice command
    const listeningPulse = (systemState === 'listening') ? (Math.sin(elapsedTime * 6.0) * 0.12) : 0.0;

    const scale = 1.0 + (breathingWave + ttsWave + listeningPulse) / len;

    positions[idx] = ox * scale;
    positions[idx + 1] = oy * scale;
    positions[idx + 2] = oz * scale;
  }
  posAttr.needsUpdate = true;

  // Outer Orb continuous rotation
  outerOrb.rotation.y = elapsedTime * 0.12;
  outerOrb.rotation.x = Math.sin(elapsedTime * 0.08) * 0.15;

  // 4. Inner Core State-Modulated Rotation Speed
  let innerSpeed = 0.02; // Normal idle speed
  if (systemState === 'listening') {
    innerSpeed = 0.005;  // Rotates slower when listening to user
  } else if (systemState === 'processing') {
    innerSpeed = 0.09;   // Rotates faster when processing / synthesizing
  } else if (systemState === 'speaking') {
    innerSpeed = 0.035;  // Moderate pace during TTS speech
  }

  innerCore.rotation.y += innerSpeed;
  innerCore.rotation.z += innerSpeed * 0.6;

  renderer.render(scene, camera);
}

animate();

// ============================================================================
// 3. TEXT-TO-SPEECH (TTS) SYNTHESIS CONTROLLER & PREEMPTION MANAGER
// ============================================================================
let speechTimeout = null;
let currentSpeechSeq = 0;
let currentTtsAudio = null;
let ttsAbortController = null;
let queryAbortController = null;

function stopAllSpeech() {
  currentSpeechSeq++;
  if (ttsAbortController) {
    try { ttsAbortController.abort(); } catch (e) {}
    ttsAbortController = null;
  }
  if (currentTtsAudio) {
    try {
      currentTtsAudio.pause();
      currentTtsAudio.src = '';
    } catch (e) {}
    currentTtsAudio = null;
  }
  if ('speechSynthesis' in window) {
    try { window.speechSynthesis.cancel(); } catch (e) {}
  }
  clearTimeout(speechTimeout);
  isSpeaking = false;
}

function speakResponse(text, seq) {
  if (!text) return;
  if (seq !== undefined && seq !== currentSpeechSeq) {
    return;
  }
  if (!('speechSynthesis' in window)) {
    console.warn("SpeechSynthesis is not supported in this browser.");
    isSpeaking = false;
    syncSystemState('idle');
    return;
  }

  window.speechSynthesis.cancel();
  clearTimeout(speechTimeout);

  // 1. Format text with natural pauses and acronym normalization
  let cleanText = text.replace(/[*_#`]/g, '').trim();
  cleanText = cleanText.replace(/\bJ\.?A\.?R\.?V\.?I\.?S\.?\b/gi, 'Jarvis');
  cleanText = cleanText.replace(/([.!?])\s+/g, '$1 ... ');
  cleanText = cleanText.replace(/,\s*/g, ', ... ');

  const utterance = new SpeechSynthesisUtterance(cleanText);
  // Calm, composed speech pacing with natural breath time
  utterance.rate = 0.92;
  utterance.pitch = 1.0;
  utterance.lang = 'en-US';

  const voices = window.speechSynthesis.getVoices();
  const englishVoice = voices.find(v =>
    v.lang.startsWith('en') &&
    (v.name.includes('Natural') || v.name.includes('Google') || v.name.includes('Daniel') || v.name.includes('David'))
  );
  if (englishVoice) {
    utterance.voice = englishVoice;
  }

  // Do NOT deform orb until words actually sound
  isSpeaking = false;
  syncSystemState('processing');

  utterance.onboundary = (e) => {
    if (seq !== undefined && seq !== currentSpeechSeq) {
      window.speechSynthesis.cancel();
      return;
    }
    if (!isSpeaking && e.name === 'word') {
      isSpeaking = true;
      syncSystemState('speaking');
    }
  };

  utterance.onstart = () => {
    if (seq !== undefined && seq !== currentSpeechSeq) {
      window.speechSynthesis.cancel();
      return;
    }
    setTimeout(() => {
      if (!isSpeaking && (seq === undefined || seq === currentSpeechSeq)) {
        isSpeaking = true;
        syncSystemState('speaking');
      }
    }, 160);
  };

  utterance.onend = () => {
    if (seq === undefined || seq === currentSpeechSeq) {
      isSpeaking = false;
      clearTimeout(speechTimeout);
      syncSystemState('idle');
    }
  };

  utterance.onerror = (e) => {
    console.warn("TTS utterance error:", e);
    isSpeaking = false;
    clearTimeout(speechTimeout);
    syncSystemState('idle');
  };

  window.jarvisUtterance = utterance;

  const estimatedDurationMs = Math.max(3000, cleanText.length * 110);
  speechTimeout = setTimeout(() => {
    if (isSpeaking && (seq === undefined || seq === currentSpeechSeq)) {
      isSpeaking = false;
      syncSystemState('idle');
    }
  }, estimatedDurationMs);

  window.speechSynthesis.speak(utterance);
}

async function playAssistantVoice(text, audioUrl) {
  if (!text) return;

  // Interrupt and cancel any currently playing or in-flight speech
  stopAllSpeech();
  const mySeq = currentSpeechSeq;

  // 1. If backend TTS audio_url is provided, stream neural audio
  if (audioUrl) {
    try {
      syncSystemState('processing');
      ttsAbortController = new AbortController();

      // Append compression strength percentage to audioUrl
      const compSlider = document.getElementById('audio-compression-slider');
      const sizePct = compSlider ? parseInt(compSlider.value, 10) : (window.currentCompressionPct || 100);
      let finalAudioUrl = audioUrl;
      const sep = finalAudioUrl.includes('?') ? '&' : '?';
      finalAudioUrl += `${sep}size_pct=${sizePct}&_t=${Date.now()}`;

      const fetchStart = performance.now();
      const resp = await fetch(finalAudioUrl, { signal: ttsAbortController.signal });
      if (!resp.ok) {
        throw new Error(`TTS HTTP error ${resp.status}`);
      }

      // If a newer request was dispatched while waiting for network, discard immediately!
      if (mySeq !== currentSpeechSeq) {
        return;
      }

      const clientElapsedMs = Math.round(performance.now() - fetchStart);
      const serverTtsMs = resp.headers.get('X-TTS-Latency-Ms');
      const finalTtsMs = serverTtsMs ? parseFloat(serverTtsMs) : clientElapsedMs;
      const ttsSeconds = (finalTtsMs / 1000).toFixed(2);

      // Update HUD benchmark display with real generation time
      const latTtsEl = document.getElementById('lat-tts');
      if (latTtsEl) {
        latTtsEl.textContent = `${finalTtsMs.toFixed(1)} ms (${ttsSeconds}s)`;
        latTtsEl.style.color = '#00ff88';
      }

      const blob = await resp.blob();
      if (mySeq !== currentSpeechSeq) return;

      // Update Audio Payload size metric in HUD
      const audioSizeEl = document.getElementById('audio-size-metric');
      if (audioSizeEl) {
        const kbSize = (blob.size / 1024).toFixed(1);
        if (sizePct >= 98) {
          audioSizeEl.textContent = `${kbSize} KB (100% WAV)`;
          audioSizeEl.style.color = '#38bdf8';
        } else {
          audioSizeEl.textContent = `${kbSize} KB (${sizePct}% size)`;
          audioSizeEl.style.color = '#00ff88';
        }
      }

      const blobUrl = URL.createObjectURL(blob);
      if (mySeq !== currentSpeechSeq) {
        URL.revokeObjectURL(blobUrl);
        return;
      }

      // Ensure any older playing audio is definitively stopped
      if (currentTtsAudio) {
        try {
          currentTtsAudio.pause();
          currentTtsAudio.src = '';
        } catch (e) {}
        currentTtsAudio = null;
      }

      const audio = new Audio();
      audio.crossOrigin = 'anonymous';
      audio.src = blobUrl;
      currentTtsAudio = audio;

      // Attach audio analyzer for physical amplitude reactivity
      ensureTtsAudioContext(audio);

      audio.addEventListener('playing', () => {
        if (mySeq !== currentSpeechSeq) {
          audio.pause();
          audio.src = '';
          return;
        }
        isSpeaking = true;
        syncSystemState('speaking');
      });

      audio.addEventListener('timeupdate', () => {
        if (mySeq !== currentSpeechSeq) {
          audio.pause();
          audio.src = '';
          return;
        }
        if (audio.currentTime > 0.05 && !audio.paused && !isSpeaking) {
          isSpeaking = true;
          syncSystemState('speaking');
        }
      });

      audio.addEventListener('waiting', () => {
        isSpeaking = false;
        if (systemStateLabel) systemStateLabel.textContent = 'BUFFERING AUDIO...';
      });

      audio.addEventListener('pause', () => {
        isSpeaking = false;
      });

      audio.addEventListener('ended', () => {
        if (mySeq === currentSpeechSeq) {
          isSpeaking = false;
          syncSystemState('idle');
          currentTtsAudio = null;
        }
        URL.revokeObjectURL(blobUrl);
      });

      audio.addEventListener('error', (e) => {
        if (mySeq !== currentSpeechSeq) return;
        console.warn("TTS audio stream error, falling back to browser synthesis:", e);
        currentTtsAudio = null;
        URL.revokeObjectURL(blobUrl);
        speakResponse(text, mySeq);
      });

      await audio.play().catch((err) => {
        if (mySeq !== currentSpeechSeq) return;
        console.warn("Audio play prevented or stream failed, falling back to browser synthesis:", err);
        currentTtsAudio = null;
        URL.revokeObjectURL(blobUrl);
        speakResponse(text, mySeq);
      });
      return;
    } catch (e) {
      if (e.name === 'AbortError') {
        // Deliberately aborted in favor of newer query
        return;
      }
      if (mySeq !== currentSpeechSeq) return;
      console.warn("Audio creation failed, falling back to browser synthesis:", e);
    }
  }

  // 2. Fallback to client browser SpeechSynthesis
  if (mySeq === currentSpeechSeq) {
    const latTtsEl = document.getElementById('lat-tts');
    if (latTtsEl) {
      latTtsEl.textContent = '0.0 ms (Browser Native)';
      latTtsEl.style.color = '#38bdf8';
    }
    speakResponse(text, mySeq);
  }
}

// Ensure voices are loaded for Chrome/Firefox
if ('speechSynthesis' in window) {
  window.speechSynthesis.onvoiceschanged = () => {
    window.speechSynthesis.getVoices();
  };
}

// ============================================================================
// 4. CROSS-BROWSER AUDIO RECORDING (Zen, Brave, Firefox, Chrome)
// ============================================================================
const micBtn = document.getElementById('mic-btn');
const queryInput = document.getElementById('query-input');
const sendBtn = document.getElementById('send-btn');
const responseText = document.getElementById('ai-response-text');
const systemStateLabel = document.getElementById('system-state-label');

function syncSystemState(state) {
  systemState = state;
  const pill = document.querySelector('.system-status-pill');
  const dot = document.querySelector('.status-dot');
  if (pill) {
    pill.classList.remove('listening', 'processing', 'speaking');
    if (state !== 'idle') pill.classList.add(state);
  }
  if (dot) {
    dot.classList.remove('listening', 'processing', 'speaking');
    if (state !== 'idle') dot.classList.add(state);
  }
  if (systemStateLabel) {
    if (state === 'listening') {
      systemStateLabel.textContent = '● LISTENING FOR COMMAND...';
    } else if (state === 'processing') {
      systemStateLabel.textContent = '⚡ REASONING & ROUTING...';
    } else if (state === 'speaking') {
      systemStateLabel.textContent = '🔊 J.A.R.V.I.S. SPEAKING...';
    } else if (state === 'idle') {
      systemStateLabel.textContent = 'SYSTEM ONLINE';
    }
  }
}

let mediaRecorder = null;
let audioChunks = [];
let activeStream = null;
let isRecording = false;
let autoStopRecordingTimer = null;

// Determine supported audio mime type
function getSupportedMimeType() {
  const types = [
    'audio/webm;codecs=opus',
    'audio/webm',
    'audio/mp4',
    'audio/ogg;codecs=opus',
    'audio/ogg',
    'audio/wav'
  ];
  for (const t of types) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(t)) {
      return t;
    }
  }
  return '';
}

async function startRecording() {
  if (isRecording) return;

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    if (location.protocol !== 'https:' && location.hostname !== 'localhost' && location.hostname !== '127.0.0.1') {
      const httpsUrl = `https://${location.hostname}:8443`;
      if (confirm(`Chrome & Safari block microphone on plain HTTP (http://${location.host}).\n\nSwitch to secure HTTPS (${httpsUrl}) to allow microphone?\n\n(Tip: Or enable http://${location.host} in chrome://flags/#unsafely-treat-insecure-origin-as-secure)`)) {
        location.href = httpsUrl;
        return;
      }
    }
    alert("Microphone access is restricted by your browser. Please access via HTTPS (https://" + location.hostname + ":8443) or check browser permissions.");
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    activeStream = stream;

    const mimeType = getSupportedMimeType();
    const options = mimeType ? { mimeType } : {};
    mediaRecorder = new MediaRecorder(stream, options);
    audioChunks = [];

    mediaRecorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) {
        audioChunks.push(event.data);
      }
    };

    // Voice Activity Detection (VAD) via Web Audio API (Auto-Send on natural silence)
    let speechDetected = false;
    let silenceStartTime = null;
    let vadAudioCtx = null;
    let vadAnalyser = null;
    let vadInterval = null;

    mediaRecorder.onstop = async () => {
      if (vadInterval) {
        clearInterval(vadInterval);
        vadInterval = null;
      }
      if (vadAudioCtx && vadAudioCtx.state !== 'closed') {
        vadAudioCtx.close().catch(() => {});
      }

      const blobType = mimeType || 'audio/webm';
      const audioBlob = new Blob(audioChunks, { type: blobType });

      // Stop all mic tracks
      if (activeStream) {
        activeStream.getTracks().forEach(track => track.stop());
        activeStream = null;
      }

      await sendAudioForTranscription(audioBlob);
    };

    mediaRecorder.start(200);
    isRecording = true;
    systemState = 'listening';

    micBtn.classList.add('listening');
    systemStateLabel.textContent = 'LISTENING... (Speak now)';
    responseText.textContent = "Listening... Speak naturally (submits automatically when you finish speaking, or click mic to send).";

    try {
      vadAudioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const vadSource = vadAudioCtx.createMediaStreamSource(stream);
      vadAnalyser = vadAudioCtx.createAnalyser();
      vadAnalyser.fftSize = 256;
      vadSource.connect(vadAnalyser);

      const vadData = new Uint8Array(vadAnalyser.frequencyBinCount);

      vadInterval = setInterval(() => {
        if (!isRecording) {
          clearInterval(vadInterval);
          vadInterval = null;
          if (vadAudioCtx && vadAudioCtx.state !== 'closed') {
            vadAudioCtx.close().catch(() => {});
          }
          return;
        }

        vadAnalyser.getByteFrequencyData(vadData);
        let sum = 0;
        for (let i = 0; i < vadData.length; i++) sum += vadData[i];
        const micLevel = sum / (vadData.length * 255.0);

        const autoSilenceCheckbox = document.getElementById('auto-silence-checkbox');
        const autoSilenceActive = autoSilenceCheckbox ? autoSilenceCheckbox.checked : true;

        if (micLevel > 0.02) {
          // User is actively speaking
          speechDetected = true;
          silenceStartTime = null;
          systemStateLabel.textContent = 'LISTENING... (Voice detected)';
        } else {
          // Silence or natural pause
          if (autoSilenceActive && speechDetected) {
            if (silenceStartTime === null) {
              silenceStartTime = Date.now();
            } else if (Date.now() - silenceStartTime > 1600) {
              // 1.6s of natural silence after speech -> submit
              console.log("Natural silence detected for 1.6s after speech. Submitting.");
              clearInterval(vadInterval);
              vadInterval = null;
              if (vadAudioCtx && vadAudioCtx.state !== 'closed') {
                vadAudioCtx.close().catch(() => {});
              }
              stopRecording();
            }
          }
        }
      }, 100);
    } catch (vadErr) {
      console.warn("VAD analyser warning:", vadErr);
    }

    // Safety ceiling (60s) so speech is never cut off prematurely
    clearTimeout(autoStopRecordingTimer);
    autoStopRecordingTimer = setTimeout(() => {
      if (isRecording) {
        console.log("Max recording duration reached (60s). Submitting.");
        stopRecording();
      }
    }, 60000);

  } catch (err) {
    console.error("Microphone access error:", err);
    isRecording = false;
    systemState = 'idle';
    micBtn.classList.remove('listening');
    systemStateLabel.textContent = 'SYSTEM ONLINE';
    if (err.name === 'NotAllowedError' || err.name === 'PermissionDeniedError') {
      responseText.textContent = "Microphone permission blocked in Chrome. Tap the lock/tune icon in the address bar -> Permissions -> allow Microphone, then reload.";
    } else {
      responseText.textContent = `Microphone error (${err.message || err.name || 'Unavailable'}). Check browser permissions or type in the textbox.`;
    }
  }
}

function stopRecording() {
  clearTimeout(autoStopRecordingTimer);
  if (!isRecording) return;
  isRecording = false;
  micBtn.classList.remove('listening');

  if (mediaRecorder && mediaRecorder.state !== 'inactive') {
    mediaRecorder.stop();
  }
}

async function sendAudioForTranscription(audioBlob) {
  if (queryAbortController) {
    try { queryAbortController.abort(); } catch (e) {}
  }
  queryAbortController = new AbortController();

  stopAllSpeech();

  syncSystemState('processing');
  if (systemStateLabel) systemStateLabel.textContent = 'TRANSCRIBING & REASONING...';
  if (responseText) responseText.textContent = "Transcribing voice via local faster-whisper...";

  try {
    const formData = new FormData();
    formData.append('file', audioBlob, 'speech.webm');

    const res = await fetch('/api/query_audio', {
      method: 'POST',
      body: formData,
      signal: queryAbortController.signal
    });

    const data = await res.json();
    handleQueryResult(data);

  } catch (err) {
    if (err.name === 'AbortError') return;
    syncSystemState('idle');
    if (responseText) responseText.textContent = `Voice processing error: ${err.message}`;
  }
}

// Mic button toggle
micBtn.addEventListener('click', () => {
  if (isRecording) {
    stopRecording();
  } else {
    startRecording();
  }
});

// ============================================================================
// 5. TEXTBOX QUERY DISPATCH
// ============================================================================
queryInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    const q = queryInput.value.trim();
    if (q) executeTextQuery(q);
  }
});

sendBtn.addEventListener('click', () => {
  const q = queryInput.value.trim();
  if (q) executeTextQuery(q);
});

function updateUserQueryBanner(text, listeningMode = false) {
  const bubble = document.getElementById('user-bubble');
  const textEl = document.getElementById('user-query-text');
  if (!bubble || !textEl) return;
  const clean = (text || '').trim();
  if (listeningMode) {
    bubble.classList.remove('hidden');
    bubble.classList.add('listening');
    textEl.textContent = clean ? `"${clean}"` : 'Listening...';
    return;
  }
  bubble.classList.remove('listening');
  if (clean) {
    bubble.classList.remove('hidden');
    textEl.textContent = `"${clean}"`;
  }
}

async function executeTextQuery(query) {
  if (queryAbortController) {
    try { queryAbortController.abort(); } catch (e) {}
  }
  queryAbortController = new AbortController();

  stopAllSpeech();

  syncSystemState('processing');
  updateUserQueryBanner(query, false);
  if (systemStateLabel) systemStateLabel.textContent = 'REASONING & ROUTING...';
  if (responseText) responseText.textContent = `Processing...`;

  try {
    const res = await fetch('/api/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query: query }),
      signal: queryAbortController.signal
    });

    const data = await res.json();
    handleQueryResult(data);

  } catch (err) {
    if (err.name === 'AbortError') return;
    syncSystemState('idle');
    if (responseText) responseText.textContent = `Error executing query: ${err.message}`;
  }
}

function handleQueryResult(data) {
  // Update query textbox and HUD user-input banner with transcribed/typed text
  if (data.query) {
    queryInput.value = data.query;
    window.currentLastQuery = data.query;
    updateUserQueryBanner(data.query, false);
  }

  // Update AI Response Text
  const answer = data.response_text || "Query executed.";
  responseText.textContent = answer;

  // Update 3-Tier Latency Benchmark Card
  const tier = data.selected_tier || 'EDGE';
  const badge = document.getElementById('tier-badge');
  badge.textContent = tier;
  document.getElementById('tier-reason').textContent = data.routing_reason || '';
  document.getElementById('lat-total').textContent = `${data.total_latency_ms} ms`;
  document.getElementById('lat-routing').textContent = `${data.routing_latency_ms} ms`;
  document.getElementById('lat-inference').textContent = `${data.inference_latency_ms} ms`;
  const latTts = document.getElementById('lat-tts');
  if (latTts) {
    latTts.textContent = 'SYNTHESIZING...';
    latTts.style.color = '#ffb300';
  }

  // Color code tier badge
  if (tier === 'EDGE') {
    badge.style.background = '#00f0ff';
    badge.style.color = '#000';
  } else if (tier === 'LAN') {
    badge.style.background = '#00ff88';
    badge.style.color = '#000';
  } else {
    badge.style.background = '#ffb300';
    badge.style.color = '#000';
  }

  // Refresh HUD components
  updateTelemetry(data.state, data.telemetry);
  updateMedia(data.media);

  // Trigger TTS voice out loud (Plays Qwen3-TTS neural audio with browser fallback)
  playAssistantVoice(answer, data.audio_url);
}

// ============================================================================
// 6. HUD TELEMETRY & MEDIA UPDATERS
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

// ============================================================================
// 6B. LIVE SYNCED LYRICS ENGINE (LRCLIB + Smooth Timestamp Interpolation)
// ============================================================================
const lyricsState = {
  trackKey: '',
  loadingKey: '',
  synced: false,
  lines: [],
  activeIdx: -1,
  isPlaying: false,
  basePosMs: null,
  durationMs: null,
  baseClockMs: 0,
};

function formatMediaTime(ms) {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return '0:00';
  const totalSec = Math.floor(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}:${secs < 10 ? '0' : ''}${secs}`;
}

function getInterpolatedPosMs() {
  if (typeof lyricsState.basePosMs !== 'number') return null;
  if (!lyricsState.isPlaying) return lyricsState.basePosMs;
  const elapsed = Math.max(0, performance.now() - lyricsState.baseClockMs);
  const pos = lyricsState.basePosMs + elapsed;
  if (typeof lyricsState.durationMs === 'number' && lyricsState.durationMs > 0) {
    return Math.min(lyricsState.durationMs, pos);
  }
  return pos;
}

function renderLyricsDOM(payload) {
  const card = document.getElementById('lyrics-card');
  const list = document.getElementById('lyrics-list');
  const pill = document.getElementById('lyrics-mode-pill');
  if (!list || !pill || !card) return;

  lyricsState.activeIdx = -1;
  if (!payload || !payload.found) {
    lyricsState.synced = false;
    lyricsState.lines = [];
    pill.textContent = 'UNAVAILABLE';
    pill.classList.remove('synced');
    list.innerHTML = '<div class="lyrics-empty">No lyrics found for this track.</div>';
    return;
  }

  if (payload.instrumental) {
    lyricsState.synced = false;
    lyricsState.lines = [];
    pill.textContent = 'INSTRUMENTAL';
    pill.classList.remove('synced');
    list.innerHTML = '<div class="lyrics-empty">♪ Instrumental track ♪</div>';
    return;
  }

  lyricsState.synced = Boolean(payload.synced);
  lyricsState.lines = Array.isArray(payload.lines) ? payload.lines : [];
  pill.textContent = lyricsState.synced ? 'SYNCED' : 'PLAIN';
  pill.classList.toggle('synced', lyricsState.synced);
  card.classList.remove('lyrics-idle');

  list.innerHTML = '';
  const frag = document.createDocumentFragment();
  lyricsState.lines.forEach((line, idx) => {
    const div = document.createElement('div');
    div.className = lyricsState.synced ? 'lyric-line' : 'lyric-line plain';
    div.dataset.idx = String(idx);
    div.textContent = line.text || '♪';
    frag.appendChild(div);
  });
  list.appendChild(frag);
  syncLyricsHighlight(true);
}

async function ensureLyricsLoaded(track, artist, durationMs) {
  const card = document.getElementById('lyrics-card');
  const list = document.getElementById('lyrics-list');
  const pill = document.getElementById('lyrics-mode-pill');

  const cleanTrack = (track || '').trim();
  const cleanArtist = (artist || '').trim();
  if (!cleanTrack || cleanTrack === 'None' || cleanTrack === 'Daily Ambient Radio') {
    if (lyricsState.trackKey !== '') {
      lyricsState.trackKey = '';
      lyricsState.lines = [];
      lyricsState.synced = false;
      if (card) card.classList.add('lyrics-idle');
      if (pill) { pill.textContent = 'IDLE'; pill.classList.remove('synced'); }
      if (list) list.innerHTML = '<div class="lyrics-empty">Waiting for music playback...</div>';
    }
    return;
  }

  const key = `${cleanTrack.toLowerCase()}|||${cleanArtist.toLowerCase()}`;
  if (key === lyricsState.trackKey || key === lyricsState.loadingKey) return;

  lyricsState.loadingKey = key;
  if (card) card.classList.remove('lyrics-idle');
  if (pill) { pill.textContent = 'LOADING...'; pill.classList.remove('synced'); }
  if (list) list.innerHTML = '<div class="lyrics-empty">Fetching synced lyrics...</div>';

  try {
    const qs = new URLSearchParams({ track: cleanTrack, artist: cleanArtist });
    if (typeof durationMs === 'number' && durationMs > 1000) {
      qs.set('duration_s', String(Math.round(durationMs / 1000)));
    }
    const res = await fetch(`/api/lyrics?${qs.toString()}`);
    const data = await res.json();
    if (lyricsState.loadingKey !== key) return;
    lyricsState.trackKey = key;
    lyricsState.loadingKey = '';
    renderLyricsDOM(data);
  } catch (err) {
    if (lyricsState.loadingKey === key) {
      lyricsState.loadingKey = '';
      renderLyricsDOM({ found: false });
    }
  }
}

function syncLyricsHighlight(forceScroll = false) {
  const posMs = getInterpolatedPosMs();
  // Update sleek progress bar smoothly at 10 Hz
  const fillEl = document.getElementById('media-progress-fill');
  const posEl = document.getElementById('media-pos-time');
  const durEl = document.getElementById('media-dur-time');
  if (typeof posMs === 'number' && typeof lyricsState.durationMs === 'number' && lyricsState.durationMs > 0) {
    const pct = Math.max(0, Math.min(100, (posMs / lyricsState.durationMs) * 100));
    if (fillEl) fillEl.style.width = `${pct.toFixed(2)}%`;
    if (posEl) posEl.textContent = formatMediaTime(posMs);
    if (durEl) durEl.textContent = formatMediaTime(lyricsState.durationMs);
  }

  if (!lyricsState.synced || !lyricsState.lines.length || typeof posMs !== 'number') return;

  // Small +220ms lookahead feels natural for reading ahead of vocals
  const targetMs = posMs + 220;
  let newIdx = -1;
  for (let i = 0; i < lyricsState.lines.length; i++) {
    const t = lyricsState.lines[i].time_ms;
    if (typeof t === 'number' && t <= targetMs) {
      newIdx = i;
    } else if (typeof t === 'number' && t > targetMs) {
      break;
    }
  }

  if (newIdx === lyricsState.activeIdx && !forceScroll) return;
  lyricsState.activeIdx = newIdx;

  const list = document.getElementById('lyrics-list');
  const viewport = document.getElementById('lyrics-viewport');
  if (!list || !viewport) return;

  const nodes = list.children;
  for (let i = 0; i < nodes.length; i++) {
    const el = nodes[i];
    el.classList.toggle('active', i === newIdx);
    el.classList.toggle('past', newIdx >= 0 && i < newIdx);
  }

  if (newIdx >= 0 && nodes[newIdx]) {
    const activeEl = nodes[newIdx];
    const targetScroll = activeEl.offsetTop - (viewport.clientHeight * 0.36) + (activeEl.clientHeight * 0.5);
    viewport.scrollTo({ top: Math.max(0, targetScroll), behavior: forceScroll ? 'auto' : 'smooth' });
  }
}

setInterval(() => syncLyricsHighlight(false), 50);

function updateMedia(media) {
  if (!media) return;
  const trackName = media.current_track || 'Daily Ambient Radio';
  const artistName = media.is_radio ? 'Spotify Dynamic Radio' : (media.current_artist || 'Local Stream');
  document.getElementById('media-track').textContent = trackName;
  document.getElementById('media-artist').textContent = artistName;

  const artEl = document.getElementById('media-art');
  if (artEl) {
    if (media.art_url) {
      if (artEl.src !== media.art_url) artEl.src = media.art_url;
      artEl.classList.remove('hidden');
    } else {
      artEl.classList.add('hidden');
    }
  }

  const progWrap = document.getElementById('media-progress-wrap');
  const wasPlaying = lyricsState.isPlaying;
  const nowPlaying = media.status === 'PLAYING';
  const incomingKey = `${String(media.current_track || '').trim().toLowerCase()}|||${String(media.current_artist || '').trim().toLowerCase()}`;
  const sameTrack = incomingKey && (incomingKey === lyricsState.trackKey || incomingKey === lyricsState.loadingKey);

  lyricsState.isPlaying = nowPlaying;
  if (typeof media.position_ms === 'number' && typeof media.duration_ms === 'number' && media.duration_ms > 0) {
    const nowPerf = performance.now();
    const curInterp = getInterpolatedPosMs();
    lyricsState.durationMs = media.duration_ms;

    if (!nowPlaying || !wasPlaying || !sameTrack || typeof curInterp !== 'number') {
      lyricsState.basePosMs = media.position_ms;
      lyricsState.baseClockMs = nowPerf;
    } else {
      const drift = media.position_ms - curInterp;
      if (Math.abs(drift) > 1200) {
        // Explicit seek or track restart -> snap immediately
        lyricsState.basePosMs = media.position_ms;
        lyricsState.baseClockMs = nowPerf;
      } else if (Math.abs(drift) > 90) {
        // Gentle phase-locked slew without ever jumping backward across lyric lines
        lyricsState.basePosMs = Math.max(curInterp, curInterp + drift * 0.45);
        lyricsState.baseClockMs = nowPerf;
      }
    }
    if (progWrap) progWrap.classList.remove('hidden');
  } else {
    lyricsState.basePosMs = null;
    lyricsState.durationMs = null;
    if (progWrap) progWrap.classList.add('hidden');
  }

  const playBtn = document.getElementById('media-toggle');
  if (media.status === 'PLAYING') {
    playBtn.innerHTML = '&#10074;&#10074;'; // Pause icon
  } else {
    playBtn.innerHTML = '&#9658;'; // Play icon
  }

  ensureLyricsLoaded(media.current_track, media.current_artist, media.duration_ms);
  syncLyricsHighlight(false);
}

// Media Controls Event Listeners
document.getElementById('media-toggle').addEventListener('click', async () => {
  try {
    await fetch('/api/media/toggle', { method: 'POST' });
    fetchState();
  } catch (e) {}
});

const prevBtn = document.getElementById('media-prev');
if (prevBtn) {
  prevBtn.addEventListener('click', async () => {
    try {
      await fetch('/api/media/prev', { method: 'POST' });
      fetchState();
    } catch (e) {}
  });
}

const nextBtn = document.getElementById('media-next');
if (nextBtn) {
  nextBtn.addEventListener('click', async () => {
    try {
      await fetch('/api/media/next', { method: 'POST' });
      fetchState();
    } catch (e) {}
  });
}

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

// Audio Output Toggle (Built-in Speaker <-> HDMI TV)
let currentAudioOutput = 'speaker';
const audioOutputBtn = document.getElementById('audio-output-btn');
function updateAudioOutputUI(target) {
  if (!target) return;
  currentAudioOutput = target === 'tv' ? 'tv' : 'speaker';
  if (!audioOutputBtn) return;
  if (currentAudioOutput === 'tv') {
    audioOutputBtn.textContent = 'TV (HDMI)';
    audioOutputBtn.classList.add('tv-active');
  } else {
    audioOutputBtn.textContent = 'SPEAKER (I2S)';
    audioOutputBtn.classList.remove('tv-active');
  }
}
if (audioOutputBtn) {
  audioOutputBtn.addEventListener('click', async () => {
    const nextTarget = currentAudioOutput === 'tv' ? 'speaker' : 'tv';
    try {
      const res = await fetch('/api/audio/output', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target: nextTarget })
      });
      const data = await res.json();
      if (data && data.output) {
        updateAudioOutputUI(data.output);
      }
    } catch (e) {}
  });
}

// ============================================================================
// 6C. LIVE KINECT 3D VISION & ROOM CALIBRATION HUD CONTROLLER
// ============================================================================
const visionUiState = {
  online: false,
  mode: 'rgb', // 'rgb' or 'depth'
  webcamMode: 'raw', // 'raw', 'hud', or 'depth'
  trackingEnabled: false,
  lastFrameFetchMs: 0,
};

function updateVisionHUD(vision) {
  const card = document.getElementById('vision-card');
  const pill = document.getElementById('vision-cal-pill');
  const listEl = document.getElementById('vision-objects-list');
  const countEl = document.getElementById('vision-obj-count');
  const followBtn = document.getElementById('vision-follow-btn');
  const webcamBtn = document.getElementById('vision-webcam-btn');
  const img = document.getElementById('vision-feed-img');
  if (!card) return;

  const isOnline = Boolean(vision && vision.online);
  visionUiState.online = isOnline;
  card.classList.toggle('hidden', !isOnline);
  if (!isOnline) return;

  visionUiState.trackingEnabled = Boolean(vision.tracking_enabled);
  if (followBtn) {
    followBtn.classList.toggle('active', visionUiState.trackingEnabled);
    followBtn.textContent = visionUiState.trackingEnabled ? 'FOLLOW ON' : 'FOLLOW';
  }

  if (vision.webcam_mode) {
    visionUiState.webcamMode = vision.webcam_mode;
  }
  if (webcamBtn) {
    webcamBtn.textContent = `CAM:${String(visionUiState.webcamMode || 'raw').toUpperCase()}`;
    webcamBtn.classList.toggle('active', visionUiState.webcamMode !== 'raw');
  }

  const cal = vision.room_calibration || {};
  if (pill) {
    if (visionUiState.trackingEnabled) {
      pill.textContent = `FOLLOW ${vision.tilt_deg >= 0 ? '+' : ''}${vision.tilt_deg || 0}°`;
      pill.classList.add('calibrated');
    } else if (cal.calibrated) {
      pill.textContent = `CAL ${cal.median_depth_m || '--'}m`;
      pill.classList.add('calibrated');
    } else {
      pill.textContent = 'UNCALIBRATED';
      pill.classList.remove('calibrated');
    }
  }

  const objs = Array.isArray(vision.objects) ? vision.objects : [];
  if (countEl) countEl.textContent = String(objs.length);
  if (listEl) {
    if (!objs.length) {
      listEl.innerHTML = '<div class="vision-obj-empty">No objects detected in view</div>';
    } else {
      const frag = document.createDocumentFragment();
      objs.slice(0, 8).forEach((o) => {
        const row = document.createElement('div');
        row.className = 'vision-obj-row';
        if (o.label === 'person') row.classList.add('is-person');
        if (o.is_new === true) row.classList.add('is-new');

        const nameWrap = document.createElement('span');
        nameWrap.className = 'vision-obj-name';
        nameWrap.textContent = String(o.label || 'object').toUpperCase();
        if (o.is_new === true) {
          const badge = document.createElement('span');
          badge.className = 'vision-new-tag';
          badge.textContent = 'NEW';
          nameWrap.appendChild(badge);
        }

        const meta = document.createElement('span');
        meta.className = 'vision-obj-meta';
        const d = o.distance_cm;
        const distTxt = typeof d === 'number' ? (d >= 100 ? `${(d / 100).toFixed(2)}m` : `${Math.round(d)}cm`) : '--';
        const confTxt = typeof o.confidence === 'number' ? `${Math.round(o.confidence * 100)}%` : '';
        const secTxt = o.sector ? String(o.sector).toUpperCase() : '';
        meta.textContent = `${distTxt} · ${secTxt} · ${confTxt}`;

        row.appendChild(nameWrap);
        row.appendChild(meta);
        frag.appendChild(row);
      });
      listEl.innerHTML = '';
      listEl.appendChild(frag);
    }
  }

  // Refresh live snapshot at ~2.5 FPS without hammering Pi CPU
  const nowMs = performance.now();
  if (img && (nowMs - visionUiState.lastFrameFetchMs) >= 400) {
    visionUiState.lastFrameFetchMs = nowMs;
    const ep = visionUiState.mode === 'depth' ? '/api/vision/depth.jpg' : '/api/vision/snapshot.jpg';
    img.src = `${ep}?t=${Date.now()}`;
  }
}

const visionModeBtn = document.getElementById('vision-mode-btn');
if (visionModeBtn) {
  visionModeBtn.addEventListener('click', () => {
    visionUiState.mode = visionUiState.mode === 'rgb' ? 'depth' : 'rgb';
    visionModeBtn.textContent = visionUiState.mode === 'depth' ? 'DEPTH' : 'RGB';
    visionUiState.lastFrameFetchMs = 0;
  });
}

const visionWebcamBtn = document.getElementById('vision-webcam-btn');
if (visionWebcamBtn) {
  visionWebcamBtn.addEventListener('click', async () => {
    const order = ['raw', 'hud', 'depth'];
    const nextMode = order[(order.indexOf(visionUiState.webcamMode) + 1) % order.length];
    try {
      await fetch('/api/vision/webcam', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: nextMode }),
      });
      fetchState();
    } catch (e) {}
  });
}

const visionFollowBtn = document.getElementById('vision-follow-btn');
if (visionFollowBtn) {
  visionFollowBtn.addEventListener('click', async () => {
    try {
      await fetch('/api/vision/tracking', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !visionUiState.trackingEnabled }),
      });
      fetchState();
    } catch (e) {}
  });
}

const visionFindBtn = document.getElementById('vision-find-btn');
if (visionFindBtn) {
  visionFindBtn.addEventListener('click', async () => {
    const orig = visionFindBtn.textContent;
    visionFindBtn.textContent = 'SEEK...';
    try {
      await fetch('/api/vision/find_person', { method: 'POST' });
      fetchState();
    } catch (e) {}
    visionFindBtn.textContent = orig;
  });
}

const visionCalBtn = document.getElementById('vision-cal-btn');
if (visionCalBtn) {
  visionCalBtn.addEventListener('click', async () => {
    const orig = visionCalBtn.textContent;
    visionCalBtn.textContent = 'CAL...';
    try {
      await fetch('/api/vision/calibrate_room', { method: 'POST' });
      fetchState();
    } catch (e) {}
    visionCalBtn.textContent = orig;
  });
}

// Enable TV Kiosk Mode cleanly when ?kiosk=1 is passed
if (new URLSearchParams(window.location.search).get('kiosk') === '1') {
  document.body.classList.add('kiosk-mode');
}

// Periodic State Polling (fast 400ms interval for live voice status sync)
async function fetchState() {
  try {
    const res = await fetch('/api/state');
    const data = await res.json();
    updateTelemetry(data.state, data.telemetry);
    updateMedia(data.media);
    updateVisionHUD(data.vision);
    if (data.media && typeof data.media.volume === 'number' && document.activeElement !== volSlider) {
      volSlider.value = data.media.volume;
      document.getElementById('vol-label').textContent = `${data.media.volume}%`;
    }
    if (data.audio_output) {
      updateAudioOutputUI(data.audio_output);
    }

    // Sync hands-free voice loop state to Web companion HUD
    if (data.voice_state && !isRecording && !isSpeaking) {
      const vState = data.voice_state.toLowerCase();
      if (['idle', 'listening', 'processing', 'speaking'].includes(vState)) {
        if (systemState !== vState) {
          syncSystemState(vState);
        }
        if (vState === 'listening') {
          updateUserQueryBanner('', true);
        } else if (data.last_query) {
          updateUserQueryBanner(data.last_query, false);
        }
      }
    }

    if (data.last_query && data.last_query !== window.currentLastQuery) {
      window.currentLastQuery = data.last_query;
      if ((data.voice_state || '').toLowerCase() !== 'listening') {
        updateUserQueryBanner(data.last_query, false);
      }
    }

    if (data.robot_type) {
      document.getElementById('robot-platform').textContent = data.robot_type.toUpperCase();
    }
    if (data.last_response && data.last_response !== window.currentLastResponse) {
      window.currentLastResponse = data.last_response;
      const respEl = document.getElementById('ai-response-text');
      if (respEl) respEl.textContent = `"${data.last_response}"`;
      if (data.last_tier) {
        const badge = document.getElementById('tier-badge') || document.getElementById('selected-tier-badge');
        if (badge) {
          badge.textContent = data.last_tier;
          badge.style.background = data.last_tier === 'EDGE' ? '#00f0ff' : (data.last_tier === 'LAN' ? '#00ff88' : '#ffb300');
          badge.style.color = '#000';
        }
      }
      if (typeof data.last_latency_ms === 'number' && data.last_latency_ms > 0) {
        const latVal = document.getElementById('lat-total') || document.getElementById('total-latency-val');
        if (latVal) latVal.textContent = `${data.last_latency_ms.toFixed(1)} ms`;
      }
      if (typeof data.last_routing_latency_ms === 'number') {
        const rEl = document.getElementById('lat-routing');
        if (rEl) rEl.textContent = `${data.last_routing_latency_ms.toFixed(2)} ms`;
      }
      if (typeof data.last_inference_latency_ms === 'number') {
        const iEl = document.getElementById('lat-inference');
        if (iEl) iEl.textContent = `${data.last_inference_latency_ms.toFixed(1)} ms`;
      }
    }
  } catch (e) {}
}

fetchState();
setInterval(fetchState, 400);

// Audio Compression Strength Slider Listener
function initCompressionSlider() {
  const compressionSlider = document.getElementById('audio-compression-slider');
  const compressionLabel = document.getElementById('compression-val-label');
  if (!compressionSlider || !compressionLabel) return;

  function update() {
    const val = parseInt(compressionSlider.value, 10);
    window.currentCompressionPct = val;
    compressionLabel.textContent = val >= 98 ? '100% (Original WAV)' : `${val}% size`;
  }

  compressionSlider.addEventListener('input', update);
  compressionSlider.addEventListener('change', update);
}

// Mobile HUD Tab Navigation
function initMobileTabs() {
  const tabBtns = document.querySelectorAll('.mobile-tab-btn');
  const cards = document.querySelectorAll('.hud-card[data-tab]');
  if (!tabBtns.length) return;

  function setTab(tabName) {
    tabBtns.forEach(b => {
      b.classList.toggle('active', b.dataset.tab === tabName);
    });

    cards.forEach(c => {
      if (tabName === 'all') {
        c.classList.remove('mobile-hidden');
      } else {
        const match = c.dataset.tab === tabName;
        c.classList.toggle('mobile-hidden', !match);
      }
    });
  }

  tabBtns.forEach(btn => {
    btn.addEventListener('click', () => {
      setTab(btn.dataset.tab);
    });
  });

  // Apply default filtering on mobile screens
  if (window.innerWidth <= 900) {
    setTab('media');
  }

  window.addEventListener('resize', () => {
    if (window.innerWidth > 900) {
      cards.forEach(c => c.classList.remove('mobile-hidden'));
    } else {
      const activeBtn = document.querySelector('.mobile-tab-btn.active');
      const current = activeBtn ? activeBtn.dataset.tab : 'media';
      setTab(current);
    }
  });
}

function initDashboard() {
  initCompressionSlider();
  initMobileTabs();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initDashboard);
} else {
  initDashboard();
}

