// Adapted PCM scheduling and interruption handling from the Insurance Claim Live
// Agent Team reference (Apache-2.0). See README and third_party/reference-LICENSE.
export class Playback {
  constructor(context, onSpeakingChange = null) {
    this.context = context;
    this.onSpeakingChange = onSpeakingChange;
    this.sources = new Set();
    this.next = 0;
  }
  play(bytes) {
    const samples = new Int16Array(bytes);
    const buffer = this.context.createBuffer(1, samples.length, 24000);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
    const source = this.context.createBufferSource();
    source.buffer = buffer;
    source.connect(this.context.destination);
    const wasEmpty = this.sources.size === 0;
    this.sources.add(source);
    if (wasEmpty) this.onSpeakingChange?.(true);
    source.onended = () => {
      this.sources.delete(source);
      source.disconnect();
      if (this.sources.size === 0) this.onSpeakingChange?.(false);
    };
    const start = Math.max(this.context.currentTime, this.next);
    source.start(start);
    this.next = start + buffer.duration;
  }
  interrupt() {
    for (const source of this.sources) source.stop();
    this.sources.clear();
    this.next = 0;
    this.onSpeakingChange?.(false);
  }
}

export class SweepVoice {
  constructor(status, guidance, onState = null) {
    this.status = status;
    this.guidance = guidance;
    this.onState = onState;
    this.closed = false;
    this.muted = false;
    // Unlock output under the Start button's user gesture, before camera permission.
    this.context = new AudioContext({ sampleRate: 16000 });
    this.playback = new Playback(this.context, speaking => {
      if (!this.closed && this.ready) {
        this.onState?.(speaking ? "speaking" : "listening");
      }
    });
    this.unlocked = this.context.resume().then(() => true, () => false);
  }
  connect(base) {
    // Request the mic independently. Missing voice credentials or a denied mic
    // never block camera uploads. Release late permission grants after shutdown.
    this.microphone = navigator.mediaDevices.getUserMedia({ audio: {
      channelCount: 1, echoCancellation: true, noiseSuppression: true
    } }).then(stream => {
      if (this.closed) stream.getTracks().forEach(track => track.stop());
      else {
        this.stream = stream;
        this.setMuted(this.muted);
      }
    }, error => { this.microphoneError = error; });
    const url = new URL(base + "/voice", location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = this.socket = new WebSocket(url);
    socket.binaryType = "arraybuffer";
    this.onState?.("connecting");
    this.status("Connecting to live voice…");
    socket.onmessage = async ({ data }) => {
      if (this.closed) return;
      try {
        if (data instanceof ArrayBuffer) {
          this.playback.play(data);
          return;
        }
        const event = JSON.parse(data);
        switch (event.type) {
          case "available":
            await this.startMicrophone();
            break;
          case "ready":
            this.ready = true;
            this.onState?.(this.playback.sources.size > 0 ? "speaking" : "listening");
            this.status("Voice connected. You can interrupt the guide.");
            if (this.view) this.sendView(this.view);
            break;
          case "interrupted":
            this.playback.interrupt();
            break;
          case "guidance":
            this.guidance(event);
            break;
          case "error":
            this.close(event.message, "unavailable");
            break;
        }
      } catch (error) {
        this.close("Voice unavailable. " + error.message, "unavailable");
      }
    };
    socket.onerror = socket.onclose = () => this.close("Voice disconnected. Camera capture continues.", "disconnected");
  }
  setMuted(muted) {
    this.muted = !!muted;
    this.stream?.getAudioTracks().forEach(track => {
      track.enabled = !this.muted;
    });
    return this.muted;
  }
  sendView(view) {
    this.view = view;
    if (this.ready && this.socket.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify(view));
    }
  }
  async startMicrophone() {
    this.onState?.("connecting");
    this.status("Allow microphone access for voice guidance.");
    await this.microphone;
    if (this.closed) return;
    if (this.microphoneError) throw this.microphoneError;
    if (!await this.unlocked) throw new Error("Audio playback could not start.");
    await this.context.audioWorklet.addModule("/static/microphone.js");
    if (this.closed) return;
    const mic = this.context.createMediaStreamSource(this.stream);
    const processor = new AudioWorkletNode(this.context, "sweep-microphone");
    mic.connect(processor).connect(this.context.destination);
    processor.port.onmessage = ({ data }) => {
      if (this.ready && this.socket.readyState === WebSocket.OPEN) {
        if (this.socket.bufferedAmount > 64000) {
          this.close("Voice stopped because the audio connection fell behind.", "disconnected");
          return;
        }
        this.socket.send(data);
      }
    };
    this.stream.getAudioTracks()[0].onended = () => this.close("Microphone disconnected.", "disconnected");
    this.socket.send("start");
  }
  close(message, state = "disconnected") {
    if (this.closed) return;
    this.closed = true;
    this.ready = false;
    this.playback.interrupt();
    this.stream?.getTracks().forEach(track => track.stop());
    this.socket?.close();
    void this.context.close();
    this.onState?.(state);
    this.status(message);
  }
}

export function unlockAudioContext(sampleRate = 24000) {
  try {
    const context = new AudioContext({ sampleRate });
    void context.resume().catch(() => {});
    return context;
  } catch {
    return null;
  }
}

export function speakSummary(base, onStatus, preunlockedContext = null) {
  const url = new URL(base + "/summary-voice", location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  let context = preunlockedContext;
  let playback = context ? new Playback(context) : null;
  let gotAudio = false;
  const socket = new WebSocket(url);
  socket.binaryType = "arraybuffer";
  socket.onmessage = async ({ data }) => {
    if (data instanceof ArrayBuffer) {
      gotAudio = true;
      if (!context) {
        context = unlockAudioContext(24000);
        if (!context) {
          onStatus?.("Spoken summary audio unavailable; written summary shown below.");
          return;
        }
        playback = new Playback(context);
      }
      if (context.state === "suspended") {
        await context.resume().catch(() => {});
      }
      if (context.state !== "running") {
        onStatus?.("Audio playback blocked by browser; tap Play spoken summary.");
        return;
      }
      playback.play(data);
      return;
    }
    const event = JSON.parse(data);
    if (event.type === "unavailable") {
      onStatus?.("Spoken summary unavailable without server voice key; written summary shown below.");
    }
    if (event.type === "error" && event.message) onStatus?.(event.message);
    if (event.type === "done" && !gotAudio) {
      onStatus?.("Spoken summary audio unavailable; written summary shown below.");
    }
    if (event.type === "unavailable" || event.type === "error" || event.type === "done") {
      socket.close();
    }
  };
  socket.onerror = () => {
    onStatus?.("Spoken summary connection failed; written summary shown below.");
    socket.close();
  };
}
